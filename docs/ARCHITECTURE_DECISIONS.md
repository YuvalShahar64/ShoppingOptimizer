# Architecture Decisions
**Last Updated:** September 2026
**Project Objective:** A CLI-based shopping bot that ingests a free-text grocery list, and outputs the mathematically cheapest basket-split across Israeli supermarkets in JSON format.

## 1. Interfaces
*   **Input:** Command-line arguments (`argv`). Expects a single argument: `--list` (a comma-separated string of free-text grocery items).
*   **Output:** Standardized JSON to `stdout` containing the optimal split. It must detail which items go to which supermarket, the subtotal per supermarket, the delivery fees applied, and the grand total.

## 2. Data Pipeline
*   **Scraping:** Utilize the `OpenIsraeliSupermarkets/israeli-supermarket-scarpers` package to bypass supermarket server instability.
*   **Parsing:** Utilize `OpenIsraeliSupermarkets/israeli-supermarket-parsers` to normalize the messy XMLs into structured objects.
*   **Storage:** MongoDB. Daily cron jobs will upsert parsed data (Branches, Products, Prices).
*   **Matching Strategy (V1):** V1 Hybrid Matching: Packaged goods are matched strictly by Universal Barcode. Weighed/loose items (which use chain-internal codes) are stored with chain-prefixed barcodes to prevent collisions, and will be matched via NLP assigned canonical categories (e.g., canonical_category = 'tomato'). Private labels remain excluded.

## 3. Application Core
*   **NLP Parsing Layer:** The raw `--list` input is routed to an LLM (e.g., Claude Haiku or GPT-4o-mini) constrained by a strict JSON schema prompt to convert conversational text into standard product categories.
*   **Location Strategy (V1):** Dedicated Online Branch Routing: Instead of mapping users to local physical branches, the system strictly uses the prices and inventory of the single dedicated online fulfillment branch for each chain (e.g., Shufersal ONLINE, Rami Levy Internet).
*   **Optimization Algorithm:** Combinatorial search. Because there is one online branch per chain and the number of chains is small (K ≤ 8), the engine calculates the cost of all 2^K - 1 store combinations. 
*   **Pricing Rules (V1):** 
    *   Delivery fee is a flat 30 NIS per store utilized in the split.
    *   Missing items are priced at "Infinity" to ensure the algorithm either finds a store that carries the item or splits the cart.