# Architecture Decisions
**Last Updated:** October 2026
**Project Objective:** A CLI-based shopping bot that ingests a free-text grocery list, and outputs the mathematically cheapest basket-split across Israeli supermarkets in JSON format.

## 1. Interfaces
*   **Input:** Command-line arguments (`argv`). Expects a single argument: `--list` (a comma-separated string of free-text grocery items).
*   **Output:** Standardized JSON to `stdout` containing the optimal split. It must detail which items go to which supermarket, the subtotal per supermarket, the delivery fees applied, and the grand total.

## 2. Data Pipeline
*   **Scraping:** Utilize the `OpenIsraeliSupermarkets/israeli-supermarket-scarpers` package to bypass supermarket server instability.
*   **Parsing:** Utilize `OpenIsraeliSupermarkets/israeli-supermarket-parsers` to normalize the messy XMLs into structured objects.
*   **Storage:** SQLite, a single local file (`data/shopping.db`), tables `branches`, `products`, `prices`, `branch_syncs`. The workload is one batch write a day plus relational reads (prices joined to products and branches), which fits a relational database; SQLite needs no server and no extra dependency. If the data must be shared or served, the same schema moves to a managed PostgreSQL.
*   **Sync Strategy:** Each branch's `PriceFull` file is a complete snapshot, so branches are synced one at a time, each in a single transaction: an identical snapshot (by content fingerprint) is skipped; otherwise the snapshot is diffed against the stored prices and only inserts, price changes and deletions are written. Prices missing from the snapshot are deleted, so the database never offers an item a chain no longer sells. A snapshot smaller than `min_snapshot_ratio` of the stored prices is refused. A price row's `date` is when that price took effect; a branch's freshness is its `branch_syncs.snapshot_date`. A shared product's name is owned by the chain that first listed it (`name_chain_id`); only that chain's syncs update it, so chains don't overwrite each other's spelling every day. When the owner stops selling the product, ownership is handed to a chain that still sells it. `canonical_category` survives syncs. The database holds only derived data, so a schema change is handled by rebuilding the file (checked via `PRAGMA user_version`), not by migrations.
*   **Matching Strategy (V1):** Hybrid Matching. Packaged goods share Universal Barcodes across chains. Weighed/loose items (chain-internal codes) are stored with chain-prefixed barcodes to prevent collisions. Across chains, items are matched by NLP-assigned canonical categories (e.g., canonical_category = 'tomato'), which also covers store brands.
*   **Store Brands (מותג פרטי):** Store brands are stored and marked (`is_private_label`), not excluded. A shopper who writes "milk" accepts any brand, so a chain's own brand competes like any other product and is often the cheapest. A brand restriction applies only when the shopper names a brand ("milk Tnuva"); then only that brand's products are candidates (naming a chain's brand, e.g. "milk Shufersal", selects that store brand). Store brands are recognized by `scraper.private_label_keywords`.

## 3. Application Core
*   **NLP Parsing Layer:** An LLM (Claude) constrained by strict JSON schemas, in the stages described in section 5 (NLP Layer Plan).
*   **Location Strategy (V1):** Dedicated Online Branch Routing: Instead of mapping users to local physical branches, the system strictly uses the prices and inventory of the single dedicated online fulfillment branch for each chain (e.g., Shufersal ONLINE, Rami Levy Internet).
*   **Optimization Algorithm:** Combinatorial search. Because there is one online branch per chain and the number of chains is small (K ≤ 8), the engine calculates the cost of all 2^K - 1 store combinations. 
*   **Pricing Rules (V1):** 
    *   Delivery fee is a flat 30 NIS per store utilized in the split (`optimizer.default_delivery_fee` in `config.json`).
    *   Missing items are priced at "Infinity" to ensure the algorithm either finds a store that carries the item or splits the cart.

## 4. Infrastructure & Configuration
*   **Database:** SQLite through Python's built-in `sqlite3`: no database server, no Docker, no network port. Foreign keys are enforced. `pymongo` is still installed only as a dependency of `il-supermarket-parser`; the project's own code doesn't use it.
*   **Configuration:** Tunable parameters (target chains, online-branch and private-label keywords, download folder, days of price files, database file and sync safety threshold, delivery fee) live in `config.json`, loaded and validated at startup by `src/config.py`. Facts about the published data (regulation codes, GS1 barcode rules, XML tag spellings) stay in code.
*   **Secrets:** `ANTHROPIC_API_KEY` is read from the environment or a git-ignored `.env` file (template: `.env.example`).

## 5. NLP Layer Plan
The NLP layer turns free text into basket lines and links every product to the shopper's words. It has three stages.

1.  **Product Categorization (offline, batch).** For every product without one, an LLM assigns:
    *   `canonical_category`: a shared label from a fixed list, at the granularity "product type + key attribute + size" (e.g., `milk_3pct_1l`, `tomato`, `eggs_l_12`). Products of different brands that serve the same need get the same category.
    *   `brand`: a normalized brand derived from the product name and the stored `manufacturer` (e.g., `tnuva`). Store brands get their chain's brand (e.g., `shufersal`); unknown brands stay empty.
    *   Store brands are categorized like every other product. Each product is categorized once; syncs never overwrite `canonical_category` or `brand`, so only new products cost LLM calls.
2.  **Shopping-List Parsing (per request).** The LLM converts the `--list` text into basket lines (`src/optimizer/basket.py`):
    *   the line kind and amount: weighed (kilos, in 0.5 kg steps), packaged (pack size x count) or counted (packages);
    *   the item, mapped to a `canonical_category`;
    *   `brand` **only if the shopper explicitly named one**. A brand is never inferred: "milk" has no brand, "milk Tnuva" has `brand = tnuva`, "milk Shufersal" has `brand = shufersal`.
3.  **Candidate Matching (per request).** For each line, the candidate products at each chain are the ones in the line's category. Without a brand, every brand is a candidate, store brands included. With a brand, only products of that brand are candidates. If none exist, the line is reported as unavailable with the reason "brand not sold" rather than silently substituted.
