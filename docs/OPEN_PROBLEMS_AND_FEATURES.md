# Open Problems & Features
**Last Updated:** September 2026

## 1. The Checkout Experience (Post-MVP)
*   *Current State:* The bot outputs a JSON payload.
*   *Future Target:* Generate direct deep-links to prepopulated supermarket carts, or use browser automation (like Playwright) to actively inject the basket into the user's logged-in supermarket accounts.

## 2. Private Label Resolution
*   *Problem:* Excluding private labels drops a massive vector for cost-saving (e.g., Rami Levy pasta is cheaper than Osem). However, private labels do not share barcodes. 
*   *Requirement:* We will eventually need a vector database or an LLM-based entity-matching pipeline to confidently equate "Shufersal 3% Milk" with "Tara 3% Milk".

## 3. Delivery Polygon Accuracy
*   *Problem:* City-level matching will yield false positives (e.g., a branch might deliver to North Tel Aviv but not Jaffa). 
*   *Requirement:* Map actual delivery polygons or build an automated checker that pings the supermarket's internal address-validation API.

## 4. Dynamic Delivery Fees & Minimums
*   *Problem:* V1 assumes a flat 30 NIS fee. Realistically, supermarkets offer free delivery above certain thresholds (e.g., 750 NIS) or have minimum order requirements (e.g., cannot checkout under 200 NIS). 
*   *Requirement:* The optimization algorithm needs a constraint engine to handle conditional delivery math and invalid cart states.

## 5. Out of Stock / Substitutions
*   *Problem:* If an item is universally out of stock, V1's "Infinity" pricing will cause the algorithm to fail. 
*   *Requirement:* Implement a fallback mechanism where the LLM suggests an alternative (e.g., 1L milk instead of 2L) and re-runs the pricing matrix.