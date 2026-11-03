---
name: module-design-doc
description: Write or update a one-page design doc (docs/<MODULE>.md) for a ShoppingOptimizer module, in the house style of docs/CART_FILLING.md and docs/STOCK_CHECK.md - intro, Mermaid flow, files table, key decisions, limits. Use when a module or feature is planned, built or changed and needs its one-pager, or when the user asks for "an md like the other module docs".
---

# Module Design Doc

One page a co-worker can read in two minutes to understand a module: what it does, how it flows, where the code is, why it's built this way, and what it doesn't do yet. Examples to match: `docs/CART_FILLING.md`, `docs/STOCK_CHECK.md`, `docs/SHOPPING_FLOW.md` (a cross-module flow).

## Before writing

1. Read the module's code (or the approved plan, if it isn't built yet) and the existing module docs above, so the style and wording match.
2. Gather real facts: entry points and commands, config keys, the files involved, and any numbers from live runs or tests (e.g. "13 of 23 products weren't sold there"). Never invent numbers.
3. Read `docs/ARCHITECTURE_DECISIONS.md` and `docs/OPEN_PROBLEMS_AND_FEATURES.md` for decisions and open items the doc must agree with. Flag conflicts instead of silently overriding a teammate's decisions.

## File

`docs/<MODULE_NAME>.md`, upper snake case (`STOCK_CHECK.md`). Sections in this order, nothing else:

~~~markdown
# <Module Name>: Design in One Page

*Status: planned, not built yet.*        <- only while it isn't built; remove once it is

<One paragraph: the problem, what the module does about it, what it takes and
returns, and its scope ("Shufersal only, for now"). Use a real number if one exists.>

<Optional: how to run it, one sentence plus one code block with the command.>

## Flow

```mermaid
flowchart TD
    A[input] --> B{decision?}
    B -- yes --> C[step]
    B -- no --> X[stop, exit 2]
```

<One sentence on where it runs, e.g. "Everything runs in a hidden browser, without logging in.">

## Files

| File | Role |
|---|---|
| `src/<module>/<file>.py` | <what it does, in a few words> |
| `config.json` -> `<section>` | <the keys, and folders that aren't committed> |

## Key Decisions

- **<The decision, as a short bold claim>.** <Why, in one or two sentences; what was tried and dropped, if anything.>

## Limits

- <What it doesn't do yet, one line each. End with how it's tested, e.g. "Tests use a fake site, never the live one.">
~~~

## Style

- Short: about one screen. Plain words, no marketing, no hedging.
- **Flow:** `flowchart TD`, labels in plain words, `<br/>` for line breaks inside a node, edge labels for decisions (`-- yes -->`). Show the shopper's interactions (windows, questions) as their own nodes. Keep it under about 20 nodes. Avoid parentheses and quotes inside node labels, since they break Mermaid.
- **Files:** every file a reader would open to change the behavior, including shared helpers and the config section.
- **Key decisions:** each bullet starts with a bold one-line claim followed by the reason. Include rejected alternatives that a reader might otherwise propose again.
- **Limits:** honest and specific; link to the open-problems section when there is one.
- Use the code's real names for flags, fields, reasons and paths (`--fill-cart`, `unavailable`, `not_in_stock`).

## After writing

- Link the doc from the module's README section ("A one-page overview with a flow diagram is in ...") and from its bullet in `docs/ARCHITECTURE_DECISIONS.md`.
- If the module changes another module's flow, update that module's doc too (e.g. the stock check changed `CART_FILLING.md`'s flow), plus `docs/SHOPPING_FLOW.md` if the overall flow changed.
- When a planned module is built, remove the status line and replace planned numbers with ones from the live run.
