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
*   **Matching Strategy (V1):** V1 Hybrid Matching: Packaged goods are matched strictly by Universal Barcode. Weighed/loose items (which use chain-internal codes) are stored with chain-prefixed barcodes to prevent collisions, and will be matched via NLP assigned canonical categories (e.g., canonical_category = 'tomato'). Private labels remain excluded.

## 3. Application Core
*   **NLP Parsing Layer:** The raw `--list` input is routed to an LLM (e.g., Claude Haiku or GPT-4o-mini) constrained by a strict JSON schema prompt to convert conversational text into standard product categories.
*   **Location Strategy (V1):** Dedicated Online Branch Routing: Instead of mapping users to local physical branches, the system strictly uses the prices and inventory of the single dedicated online fulfillment branch for each chain (e.g., Shufersal ONLINE, Rami Levy Internet).
*   **Optimization Algorithm:** Combinatorial search. Because there is one online branch per chain and the number of chains is small (K ≤ 8), the engine calculates the cost of all 2^K - 1 store combinations. 
*   **Pricing Rules (V1):** 
    *   Delivery fee is a flat 30 NIS per store utilized in the split (`optimizer.default_delivery_fee` in `config.json`).
    *   Missing items are priced at "Infinity" to ensure the algorithm either finds a store that carries the item or splits the cart.

## 4. Infrastructure & Configuration
*   **Database:** SQLite through Python's built-in `sqlite3`: no database server, no Docker, no network port. Foreign keys are enforced. `pymongo` is still installed only as a dependency of `il-supermarket-parser`; the project's own code doesn't use it.
*   **Configuration:** Tunable parameters (target chains, online-branch and private-label keywords, download folder, days of price files, database file and sync safety threshold, delivery fee) live in `config.json`, loaded and validated at startup by `src/config.py`. Facts about the published data (regulation codes, GS1 barcode rules, XML tag spellings) stay in code.
*   **Secrets:** `ANTHROPIC_API_KEY` is read from the environment or a git-ignored `.env` file (template: `.env.example`).
