# Shopping Flow: From a Typed List to a Cart

The shopper types a grocery list; it is matched to their personal product list, priced at every chain, split as cheaply as possible, and put into the chains' carts. The personal list's design is in ARCHITECTURE_DECISIONS.md, section 5; cart filling in `docs/CART_FILLING.md`. Steps marked *open* are in OPEN_PROBLEMS_AND_FEATURES.md, section 10.

## Flow

```mermaid
flowchart TD
    subgraph Onboarding [Onboarding: once, then as needed]
        R[receipt photos] --> R1[read the products off the receipts]
        R1 --> R2[link each product to its barcode<br/>at every chain]
        R2 --> DB[(personal list:<br/>entries, barcodes per chain)]
    end

    U[typed list:<br/>product + amount] --> M{matches an entry<br/>in the personal list?}
    DB -.-> M
    M -- one entry --> B[basket line:<br/>the entry's barcodes]
    M -- several entries<br/>e.g. cherry and tamar tomatoes --> A[ask the shopper<br/>which to prefer - open] --> B
    M -- none --> T[resolve it - open<br/>e.g. LLM suggests a similar product,<br/>the shopper confirms]
    T -- confirmed --> B
    T -- unresolved --> X[reported as unavailable]
    B --> S[stock check at the<br/>delivery address<br/>docs/STOCK_CHECK.md]
    S --> O[optimizer: cheapest split,<br/>same input, same answer]
    O --> C[cart filling<br/>docs/CART_FILLING.md]
```

## Steps

1. **Onboarding.** The personal list is built from photos of the shopper's old receipts (*open*: in V1 the list may be edited by hand instead). Each entry holds the shopper's products with their barcode at every chain that sells them: a packaged product usually has one barcode shared by all chains; a weighed product (tomatoes) has one chain-internal code per chain. The list stores every chain's barcode, not stock: stock depends on the delivery address and changes daily, so it is checked on every run (step 4).
2. **Input.** The shopper types products and amounts. Each line must be one of the basket-line forms (`src/optimizer/basket.py`): `weighed` (kilos, in 0.5 kg steps), `packaged` (pack size and unit x number of packs) or `counted` (number of packages). It is matched to the personal list ("milk" -> the shopper's Tnuva 3% milk).
3. **Processing.** Every line becomes a basket line with a set of acceptable barcodes: one for a known packaged product, several for a weighed product (one per chain), or those of several products. A line matching several entries asks the shopper (*open*); a line matching none is resolved by a mechanism still to be decided (*open*), else reported as unavailable.
4. **Stock.** Barcodes a chain doesn't deliver to the address are marked unavailable at that chain before optimizing, so the optimizer can use another product or chain (`src/stock/`, `docs/STOCK_CHECK.md`; Shufersal only so far).
5. **Optimizer.** Takes a set of barcodes per line and returns one deterministic split: the cheapest acceptable product per line, chains chosen to minimize groceries plus delivery.
6. **Cart filling.** Each chain's share goes into the shopper's cart there.
