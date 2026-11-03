# Architecture Decisions
**Last Updated:** October 2026
**Project Objective:** A CLI-based shopping bot that ingests a free-text grocery list, and outputs the mathematically cheapest basket-split across Israeli supermarkets in JSON format.

## 1. Interfaces
*   **Input:** Command-line arguments (`argv`), exactly one of:
    *   `--list`: a comma-separated string of free-text grocery items, matched against the user's personal product list (section 5) and turned into basket lines; until that is built it is refused.
    *   `--basket`: a JSON file of basket lines (`src/optimizer/basket.py`), the same format the free-text layer produces. It runs the optimizer without the free-text layer, and stays useful for testing.
*   **Output:** Standardized JSON to `stdout` containing the optimal split: which items go to which supermarket, the products and quantities (`kg` or `packages`) with their regular unit price, cost and any deal used, the subtotal and deal savings per supermarket, the delivery fees applied, the grand total, the items that couldn't be bought (with the reason) and warnings. Errors go to `stderr`; exit code 0 for a result, 1 for an `error` result, 2 for bad input.

## 2. Data Pipeline
*   **Scraping:** Utilize the `OpenIsraeliSupermarkets/israeli-supermarket-scarpers` package to bypass supermarket server instability.
*   **Parsing:** Utilize `OpenIsraeliSupermarkets/israeli-supermarket-parsers` to normalize the messy XMLs into structured objects.
*   **Storage:** SQLite, a single local file (`data/shopping.db`), tables `branches`, `products`, `prices`, `branch_syncs`, and for deals `promotions`, `promotion_items`, `promotion_syncs`. The workload is one batch write a day plus relational reads (prices joined to products and branches), which fits a relational database; SQLite needs no server and no extra dependency. If the data must be shared or served, the same schema moves to a managed PostgreSQL.
*   **Sync Strategy:** Each branch's `PriceFull` file is a complete snapshot, so branches are synced one at a time, each in a single transaction: an identical snapshot (by content fingerprint) is skipped; otherwise the snapshot is diffed against the stored prices and only inserts, price changes and deletions are written. Prices missing from the snapshot are deleted, so the database never offers an item a chain no longer sells. A snapshot smaller than `min_snapshot_ratio` of the stored prices is refused. A price row's `date` is when that price took effect; a branch's freshness is its `branch_syncs.snapshot_date`. A shared product's name is owned by the chain that first listed it (`name_chain_id`); only that chain's syncs update it, so chains don't overwrite each other's spelling every day. When the owner stops selling the product, ownership is handed to a chain that still sells it. `canonical_category` survives syncs. The database holds only derived data, so a schema change is handled by rebuilding the file (checked via `PRAGMA user_version`), not by migrations.
*   **Promotions:** Each online branch's `PromoFull` file is downloaded with its `PriceFull` file and synced the same way (per branch, identical snapshots skipped, only new, changed and ended deals written; an empty snapshot is refused while deals are stored). `src/pipeline/promotions.py` reads each chain's layout and classifies a deal as `bundle` ("2 for 55"), `buy_x_get_y` ("2+1"), `percent_off` or `weighed_price` (per kg). A deal is accepted only if its own description mentions its numbers; anything else (basket-total discounts, minimum-purchase deals, multi-group deals) is stored as unsupported, with the reason, and never applied. Coupons, test deals and ended deals are skipped. The files carry no separate club prices: club deals are promotions restricted to a club (`member_only`). A chain's deal lists can be chain-wide, so they may name products its online branch doesn't sell; those are harmless, since deals only apply to priced products.
*   **Matching Strategy (V1):** Personal-list matching. Packaged goods share Universal Barcodes across chains. Weighed/loose items (chain-internal codes) are stored with chain-prefixed barcodes to prevent collisions. What the shopper types is matched to an entry in their personal product list (section 5), and each entry carries the barcodes of the equivalent product at every chain that sells it, so store brands are linked by hand per chain. Category-based matching (`canonical_category`) is a later fallback, not part of V1.
*   **Store Brands (מותג פרטי):** Store brands are stored and marked (`is_private_label`), not excluded. Store brands are recognized by `scraper.private_label_keywords`. In V1 the shopper's own list decides the brand: an entry resolves to the specific product the shopper buys, and its links may point to a chain's store brand at chains that don't sell it. Brand-agnostic competition ("milk" accepts any brand) returns with the category fallback (section 5, Future).

## 3. Application Core
*   **Free-Text Layer:** Splits each typed line into an amount and a keyword, matches the keyword to the personal product list, and produces basket lines (section 5). Splitting is a regex or an LLM (Claude) constrained by a strict JSON schema; undecided.
*   **Location Strategy (V1):** Dedicated Online Branch Routing: Instead of mapping users to local physical branches, the system strictly uses the prices and inventory of the single dedicated online fulfillment branch for each chain (e.g., Shufersal ONLINE, Rami Levy Internet).
*   **Basket Lines:** Weighed (kilos, in `optimizer.weighed_step_kg` steps), packaged (pack size x count, units normalized to g / ml / cm) or counted (packages, e.g. "2 eggs" = 2 cartons). A line points at products by barcodes (from the personal list's links) or, later, by `canonical_category`.
*   **Line Cost per Chain (`src/optimizer/purchase.py`):** The cheapest way to buy the line at that chain: pack sizes may be mixed to reach the requested amount exactly (an unbounded knapsack), else the smallest amount above it. The chain's deals are applied within the line: only when cheaper than the regular price, active today, within their use limit, one deal per unit (no stacking), and member-only deals only where `optimizer.delivery.<chain>.club_member` is set. A line never buys more than asked to reach a deal. Deals that need units from two lines are not combined (see OPEN_PROBLEMS, section 6).
*   **Optimization Algorithm (`src/optimizer/core.py`):** An exact mixed-integer linear program (scipy / HiGHS) choosing which chain buys each line, so groceries plus delivery cost as little as possible. Delivery is per chain (`optimizer.delivery.<chain>`): a fee paid once if the chain is used (`member_fee` for club members), an optional free-delivery threshold and an optional minimum order. Ties go to the chain listed first, so results are deterministic.
*   **Stock Check (`src/stock/`):** Before optimizing, each line's products are checked against the store that delivers to the shopper's address, as a guest of the chain's site (Shufersal: `GET /assortment/test/<code>` after setting the address). A product a chain doesn't deliver there is marked on the line for that chain only (`unavailable: {chain_id: [barcodes]}`), so a barcode shared by every chain stays available elsewhere and the optimizer can fall back to another product or chain; a line left with nothing is reported as `not_in_stock`. The checked basket is still a valid basket file. Answers are cached per chain, address and day. Chains without a checker are reported as unchecked. Overview and flow diagram: `docs/STOCK_CHECK.md`.
*   **Cart Filling (`src/cart/`):** With `--fill-cart`, each chain's share of the result goes into the shopper's own cart on the chain's site, filled by a hidden Playwright browser that sends the site's own requests from inside its page (session cookies and CSRF token included). This beats clicking through the UI, which breaks with every redesign, while a real browser keeps the session and bot checks working. The goal is that the shopper only picks a delivery hour and pays. So the login session (cookies, never a password) is kept locally after one login. The delivery address is selected among the account's saved ones, or added once through the site's own SMS check, before anything else, since stock differs by delivery zone and checkout delivers to the account's selected address. Stock is checked once, before adding; what can't be bought is taken out of the result and listed before the checkout window opens. A guest cart handed over at login was tried first and dropped: the address set for it is lost at login, and the site's merge prompt needed the shopper. An address inferred from a misspelled one is used only after the shopper confirms it. One adapter per chain; Shufersal first. Overview and flow diagram: `docs/CART_FILLING.md`.
*   **Missing Items (`src/optimizer/offers.py`):** A line no chain can serve is left out of the optimization and reported with its reason (no match, brand not sold, not sold, outdated prices, wrong unit). Chains whose prices are older than `optimizer.max_price_age_days` are left out, with a warning.

## 4. Infrastructure & Configuration
*   **Database:** SQLite through Python's built-in `sqlite3`: no database server, no Docker, no network port. Foreign keys are enforced. `pymongo` is still installed only as a dependency of `il-supermarket-parser`; the project's own code doesn't use it.
*   **Configuration:** Tunable parameters (target chains, online-branch and private-label keywords, download folder, days of price files, database file and sync safety threshold, weighed step, price age limit, per-chain delivery terms and club membership, and the delivery address and session folder for cart filling) live in `config.json`, loaded and validated at startup by `src/config.py`. Facts about the published data (regulation codes, GS1 barcode rules, XML tag spellings) stay in code.
*   **User Data:** The personal product list is user-owned data and is stored apart from `shopping.db`, which is disposable and rebuilt on a schema change. V1 is one JSON file per user, edited by hand (section 5).
*   **Secrets:** `ANTHROPIC_API_KEY` is read from the environment or a git-ignored `.env` file (template: `.env.example`).

## 5. Personal Product List & Free-Text Matching
The shopper's own list of products is what turns free text into basket lines. It is built per user, not derived from the whole catalogue. The whole flow, from onboarding to cart filling, with a diagram: `docs/SHOPPING_FLOW.md`. The list stores every chain's barcode, not stock: stock depends on the delivery address and changes daily, so it is checked on every run. A typed line's amount takes one of the basket-line forms (`weighed`, `packaged` or `counted`; `src/optimizer/basket.py`).

1.  **Personal Product List.** One JSON file per user (`schema_version` at the top, stable ids). Each entry has:
    *   `keywords`: a list of the words the shopper types for it (e.g., "סבון", "סבון ידים").
    *   `products`: the products the shopper prefers for it, one or several (e.g., "חלב" lists Tnuva 3% and Yotvata 3%). Each has a name, typical amount and unit, and `links`: per chain, the barcodes of the equivalent product (a chain-prefixed code for weighed/loose items), with a confidence and a confirmed flag. Barcodes are plain values, so rebuilding `shopping.db` doesn't break the file;
    *   a `needs_info` flag for entries that have no products yet.
2.  **Adding Entries.** Two ways: *onboarding* from the products the shopper already buys (e.g., receipts; later), and *unmatched free text*, which is added as a new entry flagged `needs_info`. In V1 the file is edited by hand.
3.  **Matching a Typed Line.** The typed line is split into an amount and a keyword (regex or LLM; undecided). The keyword is matched to entries: the most specific keyword wins ("סבון" matches the entry with exactly that keyword, "סבון ידים" matches the hand-soap entry, not the shorter one). Typed text that matches several keywords equally well is reported as ambiguous, with the candidates. A line that matches nothing is added as a `needs_info` entry.
4.  **Building the Basket.** A matched entry becomes a basket line with `barcodes` from all its preferred products' links and the requested amount; the existing optimizer prices it at each chain and picks the cheapest. A `needs_info`, ambiguous or unservable line is left out of the optimization and reported with its reason, like any other unavailable line.

**File structure** (one entry shown):
```json
{
  "schema_version": 1,
  "user_id": "raza",
  "entries": [
    {
      "id": "e_milk",
      "keywords": ["חלב"],
      "needs_info": false,
      "products": [
        {
          "id": "p_milk_tnuva_3",
          "name": "חלב תנובה 3%",
          "brand": "תנובה",
          "kind": "packaged",
          "size": {"amount": 1, "unit": "l"},
          "default_qty": 2,
          "barcode_hint": null,
          "links": {
            "<chain_id>": [
              {"barcode": "7290...", "catalog_name": "חלב טרי 3% תנובה 1 ליטר",
               "confidence": 0.94, "status": "auto"}
            ]
          }
        }
      ]
    }
  ]
}
```
*   *Entered by the user:* `keywords` and `products[].name` (required); `brand`, `size` (amount and unit), `kind` (`packaged`, `weighed` or `counted`; default `packaged`), `default_qty` and `barcode_hint` (optional). Onboarding fills the same fields from receipts, plus optional `stats` (`times_bought`, `last_bought`).
*   *Linked by the system:* `links`, per `chain_id`: the barcodes found, the catalogue name (for review), `confidence` and `status` (`auto`, `confirmed`, `rejected` or `candidate`). An empty list means no match at that chain. `needs_info` is set when a product has no links at any chain.

**Linking**
1.  With a `barcode_hint`, the barcode is looked up in `products` and only checked for existence. Universal barcodes are shared across chains, so one hint can link all of them.
2.  Otherwise, per chain, `products` are filtered by `unit` and `pack_size` (from `size`) and ranked by name overlap and brand text. The `brand` column is empty until the categorization pass runs, so brand is matched against `name` and `manufacturer`.
3.  A link is made automatically (`auto`) only when the top candidate is above a confidence threshold and clearly ahead of the second; otherwise it is a `candidate` for the shopper to confirm.
4.  Linking is re-run after each pipeline sync for unlinked products and for links whose barcode has disappeared; those are reported, not silently dropped.
*   Weighed items link to chain-prefixed codes by name only (no size), so they are the least reliable links.

**Future**
*   LLM calls (the NLP layer), always as suggestions the shopper confirms; a confirmed suggestion is added to the entry's products:
    *   candidate store products for a `needs_info` entry;
    *   a substitute when a preferred product is unavailable (see OPEN_PROBLEMS, section 5).
*   Category fallback for items the shopper has never bought: a batch LLM pass assigns `canonical_category` and `brand` to products (each product once; syncs never overwrite them), and a line may then match by category with the shopper's brand preference.
