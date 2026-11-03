# Cart Filling: Design in One Page

`--fill-cart` puts the optimizer's result into the shopper's own online cart. The shopper only picks a delivery hour and pays. The only other time they're needed: logging in once, an SMS code once per new address, and confirming an address we had to guess. Shufersal only, for now.

## Flow

```mermaid
flowchart TD
    A0[stock check at the address<br/>docs/STOCK_CHECK.md] --> A[optimize basket]
    A --> B{saved session<br/>still logged in?}
    B -- no --> B1[login window<br/>shopper logs in once] --> C
    B -- yes --> C[match address to the site's spelling]
    C --> C0{exact match?}
    C0 -- no, a close name --> C2[ask: deliver there? y/N]
    C2 -- no --> X[stop, exit 2]
    C0 -- yes --> D
    C2 -- yes --> D{saved in the account?}
    D -- no --> D1[SMS window: site texts a code,<br/>shopper types it, address added] --> E
    D -- yes --> E[select it for the cart]
    E --> E1[--clear-cart: remove the earlier lines]
    E1 --> G[add the products, read the cart back]
    G --> H[safety check: take products the cart<br/>dropped or holds at 0 out of the result]
    H --> I[terminal summary: address, what was<br/>already in the cart, removed, price notes]
    I --> J[window on the cart summary:<br/>check it, pick a delivery hour, pay]
```

Everything except the windows runs in a hidden browser.

## Files

| File | Role |
|---|---|
| `src/cart/runner.py` | Orchestration: session, windows, address confirmation, summary, checkout |
| `src/cart/shufersal.py` | Shufersal's endpoints, address matching, cart read-back (and the stock question `src/stock/` asks) |
| `src/cart/interact.py` | Address confirmation and terminal output, shared with the stock check |
| `src/cart/base.py` | Shared types, the `FillReport`, removing products from the result |
| `src/cli/main.py` | `--fill-cart`, `--clear-cart`, `--city/--street/--house-number` |
| `config.json` → `cart` | Default address, window timeout, session folder (`data/sessions/`, not committed) |

## Key Decisions

- **The site's own requests, from inside a real page,** not clicking through the UI. Redesigns don't break it, and a real browser keeps cookies, the CSRF token and bot checks working.
- **Saved session, never a password.** The shopper logs in once; the cookies are kept locally.
- **The account's cart and address, not a guest cart.** A guest cart's address was lost at login, and the site's merge prompt needed the shopper.
- **The address comes first.** Stock differs by delivery zone, even within a city, and checkout delivers to the address selected on the account.
- **A guessed address is always confirmed.** Names are matched to the site's spelling (word order, abbreviations, names cut short). A typo gets the most similar name, and the run stops to ask.
- **The SMS check is never bypassed.** It's the site's own protection for adding addresses.
- **Stock is checked before optimizing** (`docs/STOCK_CHECK.md`), so the optimizer can choose another product or chain. Cart filling only reads the cart back as a last safety check: a product it dropped or holds at 0 is removed from the result and listed, not replaced. The address is confirmed once per run, shared with the stock check.
- **Earlier cart lines are left alone and listed, unless `--clear-cart` is given.** That flag removes them one by one, because the site's "empty cart" button doesn't keep the cart empty. On the logged-in cart, "add" sets a line's quantity, so ours goes on top of what's there.
- **One adapter per chain.** A new chain adds a class like `ShufersalCart` to `ADAPTERS`.

## Limits

- Only Shufersal has an adapter.
- No substitutes for removed products.
- The delivery fee isn't recomputed after removals.
- Tests use a fake site (`tests/test_cart_shufersal.py`), never the live one.
