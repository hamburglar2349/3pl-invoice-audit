# 3PL invoice audit

Checks a third-party logistics provider's freight and warehouse invoices against the contract, line by
line, and publishes what to dispute for each account.

**Everything in this repo is fictional.** The carriers, accounts, rates and shipments are generated.

## Try it

```
uv sync
uv run threepl-audit demo demo
uv run threepl-audit run demo --out out
```

Open `out/index.html`. A finished copy is in [`examples/report`](examples/report), and the files it came
from are in [`examples/demo`](examples/demo).

## What it checks

| Area | Check |
|---|---|
| Rate card | Base rate, residential fee and fuel against the contracted card |
| Weight | Billed weight against actual or dimensional weight, priced at the difference |
| Rate shopping | Whether a cheaper service of the same speed was available |
| Account rules | Freight that belongs on a customer's own carrier account |
| Duplicates | A second label for the same package, invoiced later |
| Warehouse | Rates against the contract, and units against the warehouse system's count |
| Invoice | Carrier totals against the shipment detail that supports them |

The checks measure separate gaps, so the amounts on a package add up without counting a dollar twice.
Undercharges are listed but never netted against a claim. Anything the tool can't price is reported as
*not audited*, never as passed.

## Reports by account

`run` writes a static site: an overview, plus one page per account holding only that account's figures.
It also writes `audit.xlsx` and `findings.csv` with every finding.

## Use your own contract

Put these in one folder. The demo folder is a working example of each.

| File | Holds |
|---|---|
| `config.toml` | Services, fuel and fees, account policies, warehouse rates |
| `rate_cards.xlsx` | Rate tables by weight and zone, in pounds or ounces, anywhere on any sheet |
| `shipments.csv` | One row per package |
| `invoice_totals.csv` | What the invoice charges per carrier |
| `warehouse_charges.csv` | Pick, pack, storage and receiving lines |
| `wms_units.csv` | The warehouse system's own unit counts |

Keep real invoices and rate cards out of git. `data/`, `private/` and `out/` are ignored for that purpose.

## Tests

```
uv run pytest
```

The demo plants known billing errors and records them in `planted_errors.csv`. The tests check that the
audit finds exactly those, to the cent, and nothing else. A second set checks prices worked out by hand.
