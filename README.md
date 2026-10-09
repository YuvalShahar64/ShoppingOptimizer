# ShoppingOptimizer

A CLI that takes a free-text grocery list and outputs the cheapest way to split the basket across Israeli supermarket chains as JSON.

> **Status: early scaffold.** The optimization algorithm works and is tested against mock prices. The data pipeline downloads the online branches' prices for Rami Levy and Shufersal and syncs them into a local SQLite database. The CLI parses its arguments but is not yet wired to the optimizer, and there is no NLP layer yet.

## Setup

Requires Python 3.11+.

```bash
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS / Linux
pip install -r requirements-dev.txt
copy .env.example .env         # Windows; `cp` on macOS / Linux
```

## Configuration

- **`config.json`** holds the tunable settings: target chains, online-branch and private-label keywords, the download folder, how many days of price files to fetch, the database file and its sync safety threshold, and the default delivery fee. It is loaded and validated at startup by `src/config.py` (`from src.config import settings`); an unknown or misspelled key is an error.
- **`.env`** holds secrets (`ANTHROPIC_API_KEY`). It is git-ignored; `.env.example` is the committed template. Variables already set in your environment take precedence over `.env`.

## Usage

```bash
python src/cli/main.py --list "milk, eggs, bread"
```

Currently this echoes the list to stderr and exits. stdout is reserved for the future JSON result.

## Database

Data is stored in SQLite, a single file at `data/shopping.db` (`database.path` in `config.json`, git-ignored). It uses Python's built-in `sqlite3`, so there is no server, no Docker and no network port. To browse it, open the file in a viewer such as [DB Browser for SQLite](https://sqlitebrowser.org/) or the VS Code SQLite extension.

Tables:

- `branches`: one online branch per chain.
- `products`: keyed by barcode; chain-internal codes are prefixed (e.g. `rami_levy_100`). Chains spell a shared product's name differently, so the chain that first lists a product owns its name (`name_chain_id`) and only that chain's syncs update it. When the owner stops selling the product, ownership passes to a chain that still sells it, so the name always comes from a current seller. `canonical_category` is kept across syncs.
- `prices`: the current price per product per branch; `date` is the snapshot date on which that price took effect.
- `branch_syncs`: per branch, the latest snapshot date (how fresh its prices are) and a fingerprint of its content.

Each branch's `PriceFull` file is a complete snapshot, so the pipeline syncs one branch at a time in a single transaction: an identical snapshot is skipped, otherwise only new, changed and removed prices are written, and prices missing from the snapshot are deleted. A snapshot smaller than `min_snapshot_ratio` (default 50%) of what is stored is refused, so a broken download can't wipe a branch.

The database holds only data derived from the chains' files. If the schema changes, the pipeline stops with a `SchemaVersionError`; delete `data/shopping.db` and re-run it.

## Data pipeline

```bash
python -m src.pipeline.updater
```

Downloads the `Stores` files for the V1 chains (via [il-supermarket-scraper](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers)), picks each chain's single online branch (StoreType 2/3, or an online keyword in the branch name), then downloads only those branches' `PriceFull` files from today or yesterday into `dumps/`. It parses them (via [il-supermarket-parser](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-parsers)), marks store brands (they compete like any other product unless the shopper names a brand), validates the records with Pydantic, syncs each branch into the database, and deletes superseded price files. `python -m src.pipeline.updater --no-download` re-syncs the files already on disk. `python tests/test_db_queries.py` prints a sample branch, product, price and sync record. A run takes about a minute and keeps ~30 MB on disk. Some chain sites are only reachable from Israel.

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
src/db/          Pydantic models and SQLite storage / per-branch sync
src/pipeline/    Download, parse and load of chain price files
tests/           pytest suite
```

## Roadmap

See [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md) for the V1 design and [docs/OPEN_PROBLEMS_AND_FEATURES.md](docs/OPEN_PROBLEMS_AND_FEATURES.md) for known limitations and post-V1 work.
