# Architecture Decisions
**Last Updated:** October 2026
**Project Objective:** A CLI-based shopping bot that ingests a free-text grocery list, and outputs the mathematically cheapest basket-split across Israeli supermarkets in JSON format.

## 1. Interfaces
*   **Input:** Command-line arguments (`argv`). Expects a single argument: `--list` (a comma-separated string of free-text grocery items).
*   **Output:** Standardized JSON to `stdout` containing the optimal split. It must detail which items go to which supermarket, the subtotal per supermarket, the delivery fees applied, and the grand total.

## 2. Data Pipeline
*   **Scraping:** Utilize the `OpenIsraeliSupermarkets/israeli-supermarket-scarpers` package to bypass supermarket server instability.
*   **Parsing:** Utilize `OpenIsraeliSupermarkets/israeli-supermarket-parsers` to normalize the messy XMLs into structured objects.
*   **Storage:** MongoDB (database `shopping_optimizer`; collections `branches`, `products`, `prices`). Daily cron jobs will upsert parsed data. Products are keyed by barcode and keep only the latest name; prices keep only the latest price per product per branch.
*   **Matching Strategy (V1):** V1 Hybrid Matching: Packaged goods are matched strictly by Universal Barcode. Weighed/loose items (which use chain-internal codes) are stored with chain-prefixed barcodes to prevent collisions, and will be matched via NLP assigned canonical categories (e.g., canonical_category = 'tomato'). Private labels remain excluded.

## 3. Application Core
*   **NLP Parsing Layer:** The raw `--list` input is routed to an LLM (e.g., Claude Haiku or GPT-4o-mini) constrained by a strict JSON schema prompt to convert conversational text into standard product categories.
*   **Location Strategy (V1):** Dedicated Online Branch Routing: Instead of mapping users to local physical branches, the system strictly uses the prices and inventory of the single dedicated online fulfillment branch for each chain (e.g., Shufersal ONLINE, Rami Levy Internet).
*   **Optimization Algorithm:** Combinatorial search. Because there is one online branch per chain and the number of chains is small (K ≤ 8), the engine calculates the cost of all 2^K - 1 store combinations. 
*   **Pricing Rules (V1):** 
    *   Delivery fee is a flat 30 NIS per store utilized in the split (`optimizer.default_delivery_fee` in `config.json`).
    *   Missing items are priced at "Infinity" to ensure the algorithm either finds a store that carries the item or splits the cart.

## 4. Infrastructure & Configuration
*   **Local Database:** MongoDB 7 and the mongo-express web UI run in Docker via `docker-compose.yml` (`docker compose up -d`). MongoDB listens on `localhost:27017` and mongo-express on `http://localhost:8081`. Data persists in the `shopping-mongo-data` Docker volume. Both ports are bound to `127.0.0.1` only, since MongoDB runs without authentication and mongo-express without a login; neither may be exposed beyond the local machine.
*   **Project Dependencies:** The project depends only on MongoDB's Python drivers (`motor`, `pymongo`); the database server is not installed on the host. `il-supermarket-parser` pins `pymongo==4.6.3`, which caps `motor` below 3.6.
*   **Configuration:** Tunable parameters (target chains, online-branch and private-label keywords, download folder, days of price files, database name, delivery fee) live in `config.json`, loaded and validated at startup by `src/config.py`. Facts about the published data (regulation codes, GS1 barcode rules, XML tag spellings) stay in code.
*   **Secrets:** `MONGODB_URI` and `ANTHROPIC_API_KEY` are read from the environment or a git-ignored `.env` file (template: `.env.example`).
