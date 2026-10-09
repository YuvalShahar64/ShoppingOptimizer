# Open Problems & Features
**Last Updated:** September 2026

## 1. The Checkout Experience (Post-MVP)
*   *Current State:* The bot outputs a JSON payload.
*   *Future Target:* Generate direct deep-links to prepopulated supermarket carts, or use browser automation (like Playwright) to actively inject the basket into the user's logged-in supermarket accounts.

## 2. Private Label Resolution
*   *Status:* Planned. Store brands are now stored and marked (`is_private_label`) instead of excluded, and compete as normal candidates unless the shopper names another brand. Because they don't share barcodes, they are matched across chains through the NLP-assigned `canonical_category` (see ARCHITECTURE_DECISIONS.md, section 5).
*   *Remaining risk:* Matching quality depends on categorization: a store brand assigned the wrong category is compared against the wrong products. Store brands whose name doesn't mention the chain aren't recognized as store brands; that only affects the "brand" filter, not their price competition.

## 3. Delivery Polygon Accuracy
*   *Problem:* City-level matching will yield false positives (e.g., a branch might deliver to North Tel Aviv but not Jaffa). 
*   *Requirement:* Map actual delivery polygons or build an automated checker that pings the supermarket's internal address-validation API.

## 4. Dynamic Delivery Fees & Minimums
*   *Problem:* V1 assumes a flat 30 NIS fee. Realistically, supermarkets offer free delivery above certain thresholds (e.g., 750 NIS) or have minimum order requirements (e.g., cannot checkout under 200 NIS). 
*   *Requirement:* The optimization algorithm needs a constraint engine to handle conditional delivery math and invalid cart states.

## 5. Out of Stock / Substitutions
*   *Problem:* If an item is universally out of stock, V1's "Infinity" pricing will cause the algorithm to fail. 
*   *Requirement:* Implement a fallback mechanism where the LLM suggests an alternative (e.g., 1L milk instead of 2L) and re-runs the pricing matrix.

## 6. Promotions & Club Prices
*   *Problem:* V1 prices every item at its regular shelf price. Chains also publish promotion files (multi-buy deals like "2 for 20 NIS", percentage discounts, club-member prices), which are often where the real savings are.
*   *Requirement:* Ingest the promo files and let the optimizer apply deals per store, including deals that only trigger at certain quantities or basket values.

## 7. Item Quantities
*   *Problem:* The optimizer treats each list entry as a single unit. "3 x milk" can only be expressed by repeating the item, and quantity-based promotions cannot be modeled.
*   *Requirement:* Carry an explicit quantity per item from the NLP layer through to the optimizer and the JSON output.

## 8. Search Scalability
*   *Problem:* The combinatorial search evaluates 2^K - 1 store combinations. This is trivial for K ≤ 8 chains, but infeasible if stores become individual branches (dozens per city) and prices are compared per branch.
*   *Requirement:* Either keep K small (one branch per chain per city) or replace brute force with an integer-programming or pruned search.

## 9. Expand Chain Coverage
*   *Current State:* V1 ingests only Shufersal and Rami Levy, the two chains whose dedicated online branch publishes its own price files.
*   *Future Target:* Once the MVP is fully functional with Shufersal and Rami Levy, the data pipeline needs to be scaled to ingest all other Israeli supermarket chains (Victory, Tiv Taam, Mega, Carrefour, etc.), handling their specific XML edge cases.
