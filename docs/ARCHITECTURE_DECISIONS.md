# Architecture Decisions
**Last Updated:** September 2026
**Project Objective:** A CLI-based shopping bot that ingests a free-text grocery list and city, and outputs the mathematically cheapest basket-split across Israeli supermarkets in JSON format.

## 1. Interfaces
*   **Input:** Command-line arguments (`argv`). Expects two primary arguments: `--city` (e.g., "Tel Aviv") and `--list` (a comma-separated string of free-text grocery items).
*   **Output:** Standardized JSON to `stdout` containing the optimal split. It must detail which items go to which supermarket, the subtotal per supermarket, the delivery fees applied, and the grand total.

## 2. Data Pipeline
*   **Scraping:** Utilize the `OpenIsraeliSupermarkets/israeli-supermarket-scarpers` package to bypass supermarket server instability.
*   **Parsing:** Utilize `OpenIsraeliSupermarkets/israeli-supermarket-parsers` to normalize the messy XMLs into structured objects.
*   **Storage:** MongoDB. Daily cron jobs will upsert parsed data (Branches, Products, Prices).
*   **Matching Strategy (V1):** Strict Universal Barcode matching. Store-brand private labels (מותג פרטי) are excluded from the V1 catalog to avoid complex entity resolution out of the gate.

## 3. Application Core
*   **NLP Parsing Layer:** The raw `--list` input is routed to an LLM (e.g., Claude Haiku or GPT-4o-mini) constrained by a strict JSON schema prompt to convert conversational text into standard product categories.
*   **Location Strategy (V1):** City-level granularity. If a supermarket chain has a delivery-enabled branch registered in the target city, we assume full delivery coverage for that user.
*   **Optimization Algorithm:** Combinatorial search. Because the number of available chains in a given city is small (K ≤ 8), the engine calculates the cost of all 2^K - 1 store combinations. 
*   **Pricing Rules (V1):** 
    *   Delivery fee is a flat 30 NIS per store utilized in the split.
    *   Missing items are priced at "Infinity" to ensure the algorithm either finds a store that carries the item or splits the cart.