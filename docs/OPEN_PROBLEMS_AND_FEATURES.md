# Open Problems & Features
**Last Updated:** October 2026

## 1. The Checkout Experience (Post-MVP)
*   *Status:* Shufersal solved. `--fill-cart` fills the shopper's own cart for the delivery address with a saved login session, and opens it on the cart summary, where the shopper checks it, picks a delivery hour and pays (see ARCHITECTURE_DECISIONS.md, section 3).
*   *Shufersal only:* Cart filling works only for Shufersal (`ADAPTERS` in `src/cart/runner.py`); every other chain in a result is reported as `"status": "unsupported"`, and its share has to be bought by hand. It should support every chain in `scraper.target_chains` (today Rami Levy is the missing one, and each chain added under section 9 will need its own adapter too). An adapter has to cover the same steps as `ShufersalCart`: login session, finding/adding/selecting the delivery address, stock check, adding and reading back, clearing lines, and the cart page to open.
*   *Remaining:* Products that can't be bought for the address are removed, not replaced; checking stock before optimizing, so they're never picked, is the next step (see section 5). Removing products can drop a chain below its free-delivery threshold or minimum order; the delivery fee isn't recomputed. Checkout still needs our window, since only our browser holds the session.

## 2. Private Label Resolution
*   *Status:* Planned. Store brands are now stored and marked (`is_private_label`) instead of excluded, and compete as normal candidates unless the shopper names another brand. Because they don't share barcodes, they are matched across chains through the NLP-assigned `canonical_category` (see ARCHITECTURE_DECISIONS.md, section 5).
*   *Remaining risk:* Matching quality depends on categorization: a store brand assigned the wrong category is compared against the wrong products. Store brands whose name doesn't mention the chain aren't recognized as store brands; that only affects the "brand" filter, not their price competition.

## 3. Delivery Polygon Accuracy
*   *Problem:* City-level matching will yield false positives (e.g., a branch might deliver to North Tel Aviv but not Jaffa). 
*   *Requirement:* Map actual delivery polygons or build an automated checker that pings the supermarket's internal address-validation API.

## 4. Dynamic Delivery Fees & Minimums
*   *Status:* Solved. Each chain has its own fee, free-delivery threshold, minimum order and club member fee (`optimizer.delivery` in `config.json`), and the exact solver handles them. Remaining: the values are set by hand (currently 35.90 NIS for both chains, no threshold or minimum); the chains don't publish them in their files, and real fees can depend on the delivery slot.

## 5. Out of Stock / Substitutions
*   *Partly solved:* An item no chain can serve no longer breaks the optimization: it is left out and reported with the reason, and the rest of the list is optimized. A missing pack size is made up from other sizes (2 x 1 L for 2 L).
*   *Still open:* Suggesting a real substitute (another product type, when the item is missing altogether) through the NLP layer.
*   *Next: check stock before optimizing.* A chain's online price file covers the whole chain, but each delivery address is served by one store that carries only part of it. In a 23-line Shufersal test basket for a Be'er Sheva address, 14 products weren't sold there; 9 of them are sold for a Tel Aviv address. Today these are found only while filling the cart, and are then removed (see section 1). Instead, the candidate products of each line should be checked for the delivery address before optimizing (Shufersal answers this before login: `GET /assortment/test/<code>`), so the optimizer picks only products the store sells and can fall back to another product or chain. The answers can be cached per address for the day; the cart filling's own stock check then becomes a last safety check.

## 6. Promotions & Club Prices
*   *Problem:* V1 prices every item at its regular shelf price. Chains also publish promotion files (multi-buy deals like "2 for 20 NIS", percentage discounts, club-member prices), which are often where the real savings are.
*   *Requirement:* Ingest the promo files and let the optimizer apply deals per store, including deals that only trigger at certain quantities or basket values.
*   *Status:* Mostly solved. PromoFull files are ingested (src/pipeline/promotions.py) and the purchase planner applies bundles, "2+1", percent-off and per-kg deals within each list line, with use limits, dates and club membership (`optimizer.delivery.<chain>.club_member`). There are no separate club prices in the files; club deals are promotions restricted to a club. Still open:
    *   *Deals across lines:* a deal on several products ("any 2 Persil gels for 55") is applied only when one line buys enough of it. Two lines with one Persil each don't get it, so a total can come out slightly high, never low. A deal with a use limit that two lines both count on is reported as a warning (the total may then be slightly low).
    *   *Unsupported deal shapes:* basket-total discounts, minimum-purchase deals, "buy from group A, get B discounted", and deals whose description doesn't match their numbers are stored with the reason but not applied.

## 7. Item Quantities
*   *Status:* Solved in the optimizer. Basket lines carry a kind and an amount (kilos, pack size x count, or packages; `src/optimizer/basket.py`), and quantity deals use them. Remaining: the NLP layer must produce these lines from free text (ARCHITECTURE_DECISIONS.md, section 5).

## 8. Search Scalability
*   *Status:* Solved. The brute-force search was replaced by an exact integer program (scipy / HiGHS), which solves a 70-line list across both chains in milliseconds and scales to many more stores.

## 9. Expand Chain Coverage
*   *Current State:* V1 ingests only Shufersal and Rami Levy, the two chains whose dedicated online branch publishes its own price files.
*   *Future Target:* Once the MVP is fully functional with Shufersal and Rami Levy, the data pipeline needs to be scaled to ingest all other Israeli supermarket chains (Victory, Tiv Taam, Mega, Carrefour, etc.), handling their specific XML edge cases.
