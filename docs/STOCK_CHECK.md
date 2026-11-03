# Stock Check: Design in One Page

A chain's online price file covers the whole chain, but a delivery address is served by one store that carries only part of it. In a Be'er Sheva test, 13 of 23 products weren't sold there. The stock check runs before the optimizer. It takes a basket and a delivery address, and marks what can't be bought there, so the optimizer picks only products the store sells and can fall back to another product or chain. A report lists what was taken out. Shufersal only, for now.

It runs on its own, printing a checked basket for `--basket`, or automatically inside `--fill-cart`:

```
python -m src.stock --basket examples/basket.json --city "באר שבע" --street "יעקב כהן" --house-number 1 > checked.json
```

## Flow

```mermaid
flowchart TD
    A[basket + delivery address] --> B[group each line's barcodes by chain<br/>only those the chain lists]
    B --> C{chain has<br/>a checker?}
    C -- no --> U[leave its products as they are<br/>report: unchecked]
    C -- yes --> D[match address to the site's spelling]
    D --> D0{exact match?}
    D0 -- no, a close name --> D1[ask: deliver there? y/N]
    D1 -- no --> X[stop, exit 2]
    D0 -- yes --> E
    D1 -- yes --> E[set the address as a guest<br/>no login]
    E --> F{today's answer<br/>for this address cached?}
    F -- yes --> G
    F -- no --> F1[ask the site per product:<br/>sold at this address?] --> G[mark each line's unsold barcodes<br/>for that chain only]
    U --> H
    G --> H[checked basket + report]
    H --> O[optimizer skips the marked products;<br/>a line with nothing left is<br/>reported as not in stock]
```

Everything runs in a hidden browser, without logging in.

## Files

| File | Role |
|---|---|
| `src/stock/checker.py` | `check_stock`: grouping by chain, the daily cache, marking lines, the report |
| `src/cart/interact.py` | The address confirmation and terminal output shared with cart filling |
| `src/cli/common.py` | Basket file, address flags and JSON output shared with the main CLI |
| `src/stock/__main__.py` | The standalone command: basket + address in, checked basket out |
| `src/cart/shufersal.py` | Shufersal's address matching and per-product stock question, shared with cart filling |
| `src/optimizer/basket.py`, `offers.py` | The `unavailable` field on a line, and skipping those products per chain |
| `src/cli/main.py` | Runs the check before optimizing whenever there's an address (`--fill-cart`) |
| `config.json` → `stock` | Cache folder (`data/stock/`, not committed) |

## Key Decisions

- **Before the optimizer, not during cart filling.** Found while filling, a missing product could only be dropped. Found before, the optimizer can choose another product or chain. Cart filling keeps only a read-back after adding, as a last safety check.
- **Exclusions are per chain.** A barcode shared by every chain may be out of stock at one and in stock at another. A line keeps its barcodes and gains `unavailable: {chain_id: [barcodes]}`, so the optimizer skips a product only at the chain that lacks it.
- **Lines are marked, not deleted.** A line with nothing left at any chain stays in the basket and comes out of the optimizer under `unavailable_items` with the reason `not_in_stock`, like any other line it can't serve. The output is still a valid basket file.
- **A chain is asked only about barcodes it lists.** `rami_levy_…` codes are never sent to Shufersal.
- **A guest is enough.** Answers for a guest at an address are the same as for a logged-in account at that address, so no session is needed.
- **One address step per run.** The address match and the "did you mean…?" question are shared with cart filling; a run asks at most once.
- **Cached for the day.** Answers are kept per chain, address and date; only products not asked yet today are sent.
- **One checker per chain.** A chain without one is reported as unchecked, and its products stay available.

## Limits

- Only Shufersal has a checker; Rami Levy's products are never excluded.
- Stock can change during the day; the cache keeps the morning's answer until the next day.
- No substitutes: a marked product is only skipped, never replaced.
- An unchecked chain can still get products it doesn't deliver: in the Be'er Sheva test, the optimizer moved 12 lines to Rami Levy, whose stock is unknown.
- Tests use a fake site (`tests/test_stock.py`), never the live one.
