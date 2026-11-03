# ShoppingOptimizer

A CLI that takes a grocery list and outputs the cheapest way to split the basket across Israeli supermarket chains as JSON.

> **Status:** The data pipeline downloads the online branches' prices and promotions for Rami Levy and Shufersal into a local SQLite database. The optimizer prices a basket at each chain, deals included, and finds the exact cheapest split with delivery fees. The CLI runs it on a basket file of structured lines (`--basket`). With `--fill-cart` it also fills the shopper's Shufersal cart and opens it for checkout. Free-text lists (`--list`) wait for the NLP layer, which isn't built yet.

## Setup

Requires Python 3.11+.

```bash
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS / Linux
pip install -r requirements-dev.txt
python -m playwright install chromium   # the browser that fills online carts (--fill-cart)
copy .env.example .env         # Windows; `cp` on macOS / Linux
```

## Configuration

- **`config.json`** holds the tunable settings, loaded and validated at startup by `src/config.py` (`from src.config import settings`); an unknown or misspelled key is an error.
  - `scraper`: target chains, online-branch and store-brand keywords, the download folder, how many days of files to fetch.
  - `database`: the database file and its sync safety threshold.
  - `cart`: the delivery `address` (`city`, `street`, `number`; `null` = give it on the command line) how long a window waits for you to log in, type an SMS code or check out (`checkout_window_minutes`), and where login sessions are kept (`session_directory`).
  - `stock`: where each chain's stock answers for an address are cached for the day (`cache_directory`).
  - `optimizer`: the weight step for weighed items (0.5 kg), the oldest prices still used (`max_price_age_days`), and per chain under `delivery`: the delivery `fee`, an optional `free_delivery_threshold` and `min_order`, whether you are a `club_member`, and the `member_fee` members pay instead.
- **`.env`** holds secrets (`ANTHROPIC_API_KEY`). It is git-ignored; `.env.example` is the committed template. Variables already set in your environment take precedence over `.env`.

## Usage

1. Fill the database (see [Data pipeline](#data-pipeline)):

   ```bash
   python -m src.pipeline.updater
   ```

2. Optimize a basket file:

   ```bash
   python -m src.cli.main --basket examples/basket.json
   ```

3. Optionally, check which products the store delivering to your address sells (Shufersal only for now). The output is a checked basket file for step 2; see [Stock check](#stock-check):

   ```bash
   python -m src.stock --basket examples/basket.json --city "באר שבע" --street "יעקב כהן" --house-number 10 > checked.json
   python -m src.cli.main --basket checked.json
   ```

4. Optionally, put the result in the chains' online carts (Shufersal only for now):

   ```bash
   python -m src.cli.main --basket examples/basket.json --fill-cart --city "באר שבע" --street "יעקב כהן" --house-number 10
   ```

   The stock check runs first, then your cart on the chain's site is filled for that delivery address, and a window opens on the cart summary: check it, pick a delivery hour and pay. The first run asks you to log in once, and a new address needs the SMS code the site sends. Without `--city`/`--street`/`--house-number`, `cart.address` in `config.json` is used. See [Cart filling](#cart-filling).

The result is printed as JSON on stdout; errors go to stderr. Exit codes: `0` a result (`success` or `partial`), `1` an `error` result (nothing buyable, or no chains meet their minimum order), `2` bad input or no database. `--db PATH` uses another database file.

### Basket file

A JSON list of lines, the format the free-text layer will produce (`src/optimizer/basket.py`). The shopper is assumed to know how things are sold online, so each line is written the way it's bought:

| `kind` | Amount | Example |
|---|---|---|
| `weighed` | `kg`, in steps of 0.5 kg | tomatoes 1.5 kg |
| `packaged` | `pack_size` + `unit` (גרם, ק"ג, מ"ל, ליטר, ...) x `count` | milk 1 L x 2 |
| `counted` | `count` packages; the package is part of the item | eggs (a carton of 12) x 2 |

Every line has an `item` (what the shopper wrote) and exactly one of:
- `category`: a `canonical_category`, assigned to products by the NLP layer (not yet), or
- `barcodes`: the products that serve the line.

An optional `brand` limits the line to that brand. Without one, any brand serves it, the chains' store brands included.

An optional `unavailable` (`{chain_id: [barcodes]}`, written by the [stock check](#stock-check)) lists the line's products a chain doesn't deliver to your address; they're skipped at that chain only.

```json
[
  {"kind": "weighed", "item": "עגבניות", "barcodes": ["rami_levy_100", "shufersal_7290000000022"], "kg": 1.5},
  {"kind": "packaged", "item": "ספגטי", "barcodes": ["7290000060880"], "pack_size": 500, "unit": "גרם", "count": 2},
  {"kind": "counted", "item": "ביצים L", "barcodes": ["7290001201589"], "count": 2}
]
```

### Result

```json
{
  "status": "success",
  "summary": {"chains_used": 1, "delivery_total": 35.9, "groceries_total": 18.85, "grand_total": 54.75, "deal_savings": 1.8},
  "chains": [{
    "chain_id": "7290058140886", "chain_name": "רמי לוי שיווק השקמה", "branch_name": "מרלוג אינטרנט",
    "prices_date": "2026-10-09", "delivery_fee": 35.9, "free_delivery": false, "subtotal": 18.85, "deal_savings": 1.8,
    "items": [
      {"item": "עגבניות", "cost": 8.85, "notes": [], "products": [
        {"barcode": "rami_levy_100", "name": "עגבניה", "quantity": 1.5, "quantity_unit": "kg", "unit_price": 5.9, "cost": 8.85}]},
      {"item": "ספגטי", "cost": 10.0, "notes": [], "products": [
        {"barcode": "7290000060880", "name": "ספגטי מספר 8 אסם 500 גרם", "quantity": 2, "quantity_unit": "packages",
         "unit_price": 5.9, "cost": 10.0, "deal": {"description": "פסטה אסם ספגטי 2 יח' ב-10 ש\"ח", "saving": 1.8}}]}
    ]
  }],
  "unavailable_items": [],
  "warnings": []
}
```

- `status`: `success`, `partial` (some lines couldn't be bought anywhere; they're listed in `unavailable_items` with a `reason` and `message`, e.g. `not_in_stock` when no chain delivers them to your address), or `error` (with a `message`).
- `stock` (with `--fill-cart`) is the stock check's report: per chain, whether it was `checked` (with the `address`, how many products were `asked` and the `unavailable` ones) or `unchecked`, and the items no chain delivers (`not_in_stock`).
- Money is in NIS. `unit_price` is the regular shelf price, per kg for weighed products and per package otherwise. `cost` is what those units cost, deals included.
- `deal` shows the promotion used on those units, what it saved against the regular price, and `limit_per_order` if it has one. Units of the same product bought with and without a deal are listed as separate rows.
- `notes` explain a line that couldn't be bought exactly (e.g. "2 L instead of 1.5 L: no packs add up exactly").
- `cart` (with `--fill-cart`) reports per chain what its site took: `status` (`filled`, `empty`, `error`, or `unsupported` for chains without an adapter yet), the `address` as the site spells it, `address_notes` if it was inferred from a name the site doesn't know (and confirmed), `site_subtotal`, the `added` products with the site's quantity and price (`site_quantity`, `site_cost`) and `notes` where they differ from the result (a deal may apply only at checkout or to club members), the `removed` ones with the `reason` (out of stock at this address: the cart dropped it or holds it at 0), which are also taken out of `items` and the totals, the `existing` lines that were already in the cart (`site_quantity`, `in_stock`), which are left there and so ordered too, and the `cleared` lines `--clear-cart` removed.
- `warnings` list chains left out because their prices are too old, and limited deals counted on more than one line.

## How it works

1. **Offers** (`src/optimizer/offers.py`): for each line, the matching products (by category or barcodes, then brand) and their current prices at each chain whose prices are fresh, with the chain's deals that apply today. A line no chain can serve is set aside with the reason: no match, brand not sold, not sold, outdated prices, or sold in another form.
2. **Line cost per chain** (`src/optimizer/purchase.py`): the cheapest way to buy the line there. Pack sizes can be mixed to reach the requested amount exactly (2 L as 2 x 1 L); if nothing adds up exactly, the smallest amount above it. Deals are applied within the line ("2 for 10", "2+1", % off, sale price per kg), only when cheaper than the regular price, active today, within their limit per order, one deal per unit, and member-only deals only where `club_member` is set. A line never buys more than asked just to reach a deal.
3. **The split** (`src/optimizer/core.py`): an exact mixed-integer program (scipy / HiGHS) chooses which chain buys each line so groceries plus delivery cost the least. A chain's delivery fee is paid once if it's used, waived above its free-delivery threshold, and a used chain must reach its minimum order. On the same price, the chain listed first wins, so results are deterministic.

0. **Stock check** (`src/stock/`, standalone or with `--fill-cart`): before the steps below, products a chain doesn't deliver to the address are marked on their lines; see below.
4. **Cart filling** (`src/cart/`, with `--fill-cart`): see below.

Known limits (deals across lines, unsupported deal types, hand-set delivery fees) are in [docs/OPEN_PROBLEMS_AND_FEATURES.md](docs/OPEN_PROBLEMS_AND_FEATURES.md).

## Stock check

A chain's online price file covers the whole chain, but the store that delivers to an address carries only part of it. `python -m src.stock` (and `--fill-cart`, automatically) checks each line's products there before optimizing (`src/stock/checker.py`):

1. Each chain is asked only about the basket barcodes it lists, as a guest of its site (no login), after the address is set. The address is matched and, if inferred from a misspelling, confirmed as in cart filling; the run asks at most once.
2. A product a chain doesn't deliver to the address is marked on its line for that chain only (`unavailable`), so a barcode shared by every chain stays available at the others, and the optimizer can pick another product or chain. A line nothing can be delivered for stays in the basket and comes out of the optimizer as `not_in_stock`.
3. Answers are cached per chain, address and day in `stock.cache_directory` (`data/stock/`, not committed); a second run the same day asks only about new products.

The standalone command prints the checked basket on stdout (a valid `--basket` file) and the report on stderr; `--report PATH` also saves it as JSON. Only Shufersal has a checker so far; other chains are reported as unchecked and their products stay available. A one-page overview with a flow diagram is in [docs/STOCK_CHECK.md](docs/STOCK_CHECK.md).

## Cart filling

`--fill-cart` puts each chain's share of the result into the shopper's own cart on the chain's site (`src/cart/runner.py`), using Playwright's Chromium. The shopper only picks a delivery hour and pays:

1. **Login, once.** Each chain's login session (its cookies, never a password) is kept in `cart.session_directory` (`data/sessions/`, not committed). Without a valid session, a window opens on the site's login page; it closes by itself once the shopper is in. Later runs reuse the session.
2. **Delivery address.** A hidden browser matches the address to the site's spelling ("יעקב כהן" is filed as "כהן יעקב", "שדרות" as "שד", "מודיעין-מכבים-רעות" as "מודיעין-מכבים-רעו"). A name it still can't find (a typo: "כהנ יעקב") is replaced by the most similar one the site knows, and the run asks you to confirm it before going on; an answer other than `y` stops it. It then looks for the address among the account's saved addresses. If it's there, the cart is switched to it silently. If not, it's added to the account with the name and phone of the default address. The site requires an SMS code for that, so a window opens with the site's own code popup; after that one time, runs to that address are silent. An address the site doesn't know stops the run with exit code 2 and the closest names. Stock differs between delivery zones, even within a city, so the address comes before anything else.
3. **Adding, then a safety check.** Stock was already checked before optimizing ([Stock check](#stock-check)). Each product is added by site code (Shufersal: `P_` + the barcode without a `729000` prefix and the zeros after it, e.g. `7290000060880` -> `P_60880`, `7290005287251` -> `P_5287251`; other barcodes whole), weighed ones in kilos. The cart is then read back; a product it dropped or holds at 0 is taken out of the result (a basket line left with none moves to `unavailable_items`, and the totals are updated). Lines already in the account's cart are left as they are, and a product already there gets the new quantity on top. With `--clear-cart` they're removed first, one by one (the site's own "empty cart" button doesn't keep the cart empty).
4. **Summary, then checkout.** Before any window opens, the terminal lists per chain the address (and how it was inferred), the lines that were already in the cart (with their quantity, and whether they're out of stock), what was added and removed and why, price or quantity differences, and the cart's total with the delivery fee (the site may still apply more deals of its own at checkout). Then a window opens on the chain's cart summary, where the shopper checks the cart, picks a delivery hour and pays.

Requests are sent from inside the site's page with its own session and CSRF token, the way the site's scripts send them. Only Shufersal has an adapter so far (`src/cart/shufersal.py`); other chains get `"status": "unsupported"`. A one-page design overview with a flow diagram is in [docs/CART_FILLING.md](docs/CART_FILLING.md).

## Database

Data is stored in SQLite, a single file at `data/shopping.db` (`database.path` in `config.json`, git-ignored). It uses Python's built-in `sqlite3`, so there is no server, no Docker and no network port. To browse it, open the file in a viewer such as [DB Browser for SQLite](https://sqlitebrowser.org/) or the VS Code SQLite extension.

Tables:

- `branches`: one online branch per chain.
- `products`: keyed by barcode; chain-internal codes are prefixed (e.g. `rami_levy_100`). Units are normalized (g / ml / cm / unit) with a pack size. Chains spell a shared product's name differently, so the chain that first lists a product owns its name (`name_chain_id`) and only that chain's syncs update it; when the owner stops selling it, ownership passes to a chain that still sells it. `canonical_category` and `brand` are kept across syncs.
- `prices`: the current price per product per branch; `date` is the snapshot date on which that price took effect.
- `branch_syncs`: per branch, the latest snapshot date (how fresh its prices are) and a fingerprint of its content.
- `promotions`, `promotion_items`: each branch's current deals and the products in them. A deal has a `kind` (`bundle`, `buy_x_get_y`, `percent_off`, `weighed_price`), its terms, dates, `max_uses` and `member_only`. Deals that can't be read safely are kept with `supported = 0` and the `unsupported_reason`.
- `promotion_syncs`: per branch, the latest promotions snapshot and its fingerprint.

Each branch's `PriceFull` and `PromoFull` files are complete snapshots, so the pipeline syncs one branch at a time in a single transaction: an identical snapshot is skipped, otherwise only new, changed and removed rows are written, and rows missing from the snapshot are deleted. A price snapshot smaller than `min_snapshot_ratio` (default 50%) of what is stored is refused, and so is an empty promotions snapshot while deals are stored, so a broken download can't wipe a branch.

The database holds only data derived from the chains' files. If the schema changes, the pipeline stops with a `SchemaVersionError`; delete `data/shopping.db` and re-run it.

## Data pipeline

```bash
python -m src.pipeline.updater
```

Downloads the `Stores` files for the V1 chains (via [il-supermarket-scraper](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers)) and picks each chain's single online branch (StoreType 2/3, or an online keyword in the branch name). It then downloads only those branches' `PriceFull` and `PromoFull` files from today or yesterday into `dumps/` and parses them (via [il-supermarket-parser](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-parsers)).
- **Prices:** store brands are marked (they compete like any other product unless the shopper names a brand) and the records are validated with Pydantic.
- **Promotions:** each deal is classified and accepted only if its description agrees with its numbers. Coupons, test deals and ended deals are skipped.

Each branch is then synced into the database, and superseded files are deleted. `python -m src.pipeline.updater --no-download` re-syncs the files already on disk. `python tests/test_db_queries.py` prints a sample branch, product, price and sync record.

A run takes a few minutes and keeps ~30 MB on disk. Some chain sites are only reachable from Israel, and Shufersal's site can stall around 03:00-04:00.

## Tests

```bash
python -m pytest
```

## Project layout

```
docs/            Architecture decisions and open problems
examples/        A sample basket file
src/cli/         Typer entry point, and helpers shared with src/stock
src/optimizer/   Basket lines, offers, line costs with deals, and the solver
src/stock/       Stock check at the delivery address, before optimizing (Playwright)
src/cart/        Filling the chains' online carts with a result (Playwright)
src/nlp/         (planned) LLM parsing of free-text lists into basket lines
src/db/          Pydantic models and SQLite storage / per-branch sync
src/pipeline/    Download, parse and load of chain price and promotion files
tests/           pytest suite
```

## Roadmap

See [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md) for the V1 design and [docs/OPEN_PROBLEMS_AND_FEATURES.md](docs/OPEN_PROBLEMS_AND_FEATURES.md) for known limitations and post-V1 work.
