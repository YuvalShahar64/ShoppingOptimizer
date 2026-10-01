# ShoppingOptimizer

A CLI that takes a free-text grocery list and outputs the cheapest way to split the basket across Israeli supermarket chains as JSON.

> **Status: early scaffold.** The optimization algorithm works and is tested against mock prices. The data pipeline downloads and parses the online branches' prices for Rami Levy and Shufersal (Yochananof's online branch publishes no prices), but does not store them yet. The CLI parses its arguments but is not yet wired to the optimizer, and there is no database or NLP layer.

## Setup

Requires Python 3.11+.

```bash
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS / Linux
pip install -r requirements-dev.txt
```

## Usage

```bash
python src/cli/main.py --list "milk, eggs, bread"
```

Currently this echoes the list to stderr and exits. stdout is reserved for the future JSON result.

## Data pipeline

```bash
python -m src.pipeline.updater
```

Downloads the `Stores` files for the V1 chains (via [il-supermarket-scraper](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers)), picks each chain's single online branch (StoreType 2/3, or an online keyword in the branch name), then downloads only those branches' `PriceFull` files from today or yesterday. It parses them (via [il-supermarket-parser](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-parsers)), drops private labels, deletes superseded price files, and prints the price count per online branch. A run takes about a minute and keeps ~30 MB in your temp folder. Some chain sites are only reachable from Israel.

## Tests

```bash
python -m pytest
```

## How it works

`optimize_basket()` in `src/optimizer/core.py` takes a list of items, the stores (one online branch per chain), and a price matrix (`item -> store -> price`, missing = infinity). It evaluates every non-empty combination of stores (2^K - 1 of them), buys each item at the cheapest store within the combination, adds a flat 30 NIS delivery fee per store, and returns the cheapest feasible combination.

Example output:

```json
{
  "status": "success",
  "summary": {
    "total_stores_used": 2,
    "total_delivery_fee": 60.0,
    "groceries_subtotal": 91.8,
    "grand_total": 151.8
  },
  "stores": [
    {"chain_id": "rami_levy", "delivery_fee": 30.0, "subtotal": 41.8,
     "items": [{"name": "Chicken Breast 1kg", "price": 35.0}, {"name": "Milk 3%", "price": 6.8}]},
    {"chain_id": "shufersal", "delivery_fee": 30.0, "subtotal": 50.0,
     "items": [{"name": "Huggies Size 4", "price": 50.0}]}
  ]
}
```

## Project layout

```
docs/            Architecture decisions and open problems
src/cli/         Typer entry point
src/optimizer/   Basket-split algorithm
src/nlp/         (planned) LLM parsing of free-text lists into products
src/db/          (planned) MongoDB access
src/pipeline/    Download + parse of chain price files (DB upsert planned)
tests/           pytest suite
```

## Roadmap

See [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md) for the V1 design and [docs/OPEN_PROBLEMS_AND_FEATURES.md](docs/OPEN_PROBLEMS_AND_FEATURES.md) for known limitations and post-V1 work.
