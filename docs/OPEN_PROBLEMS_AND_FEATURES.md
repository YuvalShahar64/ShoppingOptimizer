# Open Problems & Features
**Last Updated:** October 2026

## 1. The Checkout Experience (Post-MVP)
*   *Status:* Shufersal solved. `--fill-cart` fills the shopper's own cart for the delivery address with a saved login session, and opens it on the cart summary, where the shopper checks it, picks a delivery hour and pays (see ARCHITECTURE_DECISIONS.md, section 3).
*   *Shufersal only:* Cart filling works only for Shufersal (`ADAPTERS` in `src/cart/runner.py`); every other chain in a result is reported as `"status": "unsupported"`, and its share has to be bought by hand. It should support every chain in `scraper.target_chains` (today Rami Levy is the missing one, and each chain added under section 9 will need its own adapter too). An adapter has to cover the same steps as `ShufersalCart`: login session, finding/adding/selecting the delivery address, stock check, adding and reading back, clearing lines, and the cart page to open.
*   *Remaining:* Products that can't be bought for the address are removed, not replaced; checking stock before optimizing, so they're never picked, is the next step (see section 5). Removing products can drop a chain below its free-delivery threshold or minimum order; the delivery fee isn't recomputed. Checkout still needs our window, since only our browser holds the session.

## 2. Private Label Resolution
*   *Status:* Store brands are stored and marked (`is_private_label`). In V1 they are matched across chains by the links in the shopper's personal product list (ARCHITECTURE_DECISIONS.md, section 5), written by hand.
*   *Remaining risk:* A wrong link prices the shopper's product against the wrong item. Category-based matching of store brands is deferred with the category fallback.

## 3. Delivery Polygon Accuracy
*   *Problem:* City-level matching will yield false positives (e.g., a branch might deliver to North Tel Aviv but not Jaffa). 
*   *Requirement:* Map actual delivery polygons or build an automated checker that pings the supermarket's internal address-validation API.

## 4. Dynamic Delivery Fees & Minimums
*   *Status:* Solved. Each chain has its own fee, free-delivery threshold, minimum order and club member fee (`optimizer.delivery` in `config.json`), and the exact solver handles them. Remaining: the values are set by hand (currently 35.90 NIS for both chains, no threshold or minimum); the chains don't publish them in their files, and real fees can depend on the delivery slot.

## 5. Out of Stock / Substitutions
*   *Partly solved:* An item no chain can serve no longer breaks the optimization: it is left out and reported with the reason, and the rest of the list is optimized. A missing pack size is made up from other sizes (2 x 1 L for 2 L).
*   *Still open:* Suggesting a real substitute (LLM call, confirmed by the shopper) when none of the entry's preferred products is available. Example: the shopper lists Tnuva and Yotvata 3% milk, the chosen chain has neither, and the LLM suggests Tara 3%. When the optimizer finds a chain that serves the line, it builds the cart there. Whether that makes economic sense is the open part: if the rest of the cart is at one chain, opening a cart at another for one item may not pay off, so the options are to offer a substitute at the chosen chain or to drop the item. The optimizer would need to weigh this against the extra delivery cost.
*   *Next: check stock before optimizing.* A chain's online price file covers the whole chain, but each delivery address is served by one store that carries only part of it. In a 23-line Shufersal test basket for a Be'er Sheva address, 14 products weren't sold there; 9 of them are sold for a Tel Aviv address. Today these are found only while filling the cart, and are then removed (see section 1). Instead, the candidate products of each line should be checked for the delivery address before optimizing (Shufersal answers this before login: `GET /assortment/test/<code>`), so the optimizer picks only products the store sells and can fall back to another product or chain. The answers can be cached per address for the day; the cart filling's own stock check then becomes a last safety check.

## 6. Promotions & Club Prices
*   *Problem:* V1 prices every item at its regular shelf price. Chains also publish promotion files (multi-buy deals like "2 for 20 NIS", percentage discounts, club-member prices), which are often where the real savings are.
*   *Requirement:* Ingest the promo files and let the optimizer apply deals per store, including deals that only trigger at certain quantities or basket values.
*   *Status:* Mostly solved. PromoFull files are ingested (src/pipeline/promotions.py) and the purchase planner applies bundles, "2+1", percent-off and per-kg deals within each list line, with use limits, dates and club membership (`optimizer.delivery.<chain>.club_member`). There are no separate club prices in the files; club deals are promotions restricted to a club. Still open:
    *   *Deals across lines:* a deal on several products ("any 2 Persil gels for 55") is applied only when one line buys enough of it. Two lines with one Persil each don't get it, so a total can come out slightly high, never low. A deal with a use limit that two lines both count on is reported as a warning (the total may then be slightly low).
    *   *Unsupported deal shapes:* basket-total discounts, minimum-purchase deals, "buy from group A, get B discounted", and deals whose description doesn't match their numbers are stored with the reason but not applied.

## 7. Item Quantities
*   *Status:* Solved in the optimizer. Basket lines carry a kind and an amount (kilos, pack size x count, or packages; `src/optimizer/basket.py`), and quantity deals use them. Remaining: the free-text layer must split a typed line into amount and keyword (ARCHITECTURE_DECISIONS.md, section 5); regex or LLM is undecided.

## 8. Search Scalability
*   *Status:* Solved. The brute-force search was replaced by an exact integer program (scipy / HiGHS), which solves a 70-line list across both chains in milliseconds and scales to many more stores.

## 9. Expand Chain Coverage
*   *Current State:* V1 ingests only Shufersal and Rami Levy, the two chains whose dedicated online branch publishes its own price files.
*   *Future Target:* Once the MVP is fully functional with Shufersal and Rami Levy, the data pipeline needs to be scaled to ingest all other Israeli supermarket chains (Victory, Tiv Taam, Mega, Carrefour, etc.), handling their specific XML edge cases.

## 10. Personal Product List
*   *Current State:* Planned. One hand-edited JSON file per user, entries with keywords and per-chain barcode links.
*   *Open:*
    *   *Required fields:* whether `size` is required for packaged products. It makes linking much more reliable (pack size is the best filter), at the cost of one more field to enter.
    *   *Onboarding:* build the list from the products the shopper already buys (e.g., a collection of receipts), including grouping receipt lines and linking them to each chain's products. In scope question: the flow (`docs/SHOPPING_FLOW.md`) starts with receipt onboarding, while V1 here is a hand-edited file; decide whether receipts are part of V1 or the target, with hand editing as the start.
    *   *Ambiguous lines: ask or report:* a typed line matching several entries equally well (e.g., "עגבניות" with cherry and tamar tomatoes in the list). Section 5 of ARCHITECTURE_DECISIONS reports it with the candidates and leaves it out of the run; the flow asks the shopper which to prefer before optimizing. Asking serves the shopper better but adds an interactive step before the optimizer.
    *   *What "prefer" means:* when the shopper picks one of the ambiguous options, it can be the only acceptable one, or both stay acceptable with the chosen one preferred. The optimizer only knows "acceptable" (the cheapest acceptable product wins); a real preference would need something new, such as a price margin ("cherry, unless tamar is at least 3 NIS cheaper").
    *   *Several products in one entry vs. separate entries:* one entry may hold several preferred products (e.g., "חלב": Tnuva 3% and Yotvata 3%); all their barcodes go into one basket line and the cheapest wins without asking. Separate entries for them would trigger the ambiguity question instead. Which one onboarding creates decides how often the shopper is asked.
    *   *Unmatched lines (mechanism TBD):* a typed line matching no entry. V1: it is added as a `needs_info` entry and reported as unavailable. Later: an LLM suggests similar products the shopper bought or has in the list, or candidate store products, and the shopper confirms one; it is then added to the entry.
    *   *Resolving `needs_info` entries:* offer candidate store products to confirm.
    *   *Link upkeep:* a linked barcode that disappears from `shopping.db` must be reported, not silently dropped.
    *   *Multi-user storage:* a database instead of one file per user, once there are several users or cross-user queries.
    *   *Category fallback:* the catalogue-wide categorization pass, for items the shopper never bought.
