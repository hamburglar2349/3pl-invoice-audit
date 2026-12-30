"""Load one billing period's files from a folder."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from .audit import Shipment, WarehouseLine
from .config import cents


@dataclass(frozen=True)
class Period:
    shipments: list[Shipment]
    warehouse: list[WarehouseLine]
    wms_units: dict[tuple[str, str, str], Decimal]
    invoice_totals: dict[tuple[str, str], Decimal]


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def _shipment(r: dict[str, str]) -> Shipment:
    dims = [r["length"], r["width"], r["height"]]
    return Shipment(
        invoice=r["invoice"], tracking=r["tracking"], shipment_id=r["shipment_id"], account=r["account"],
        service=r["service"], ship_date=date.fromisoformat(r["ship_date"]),
        invoiced_date=date.fromisoformat(r["invoiced_date"]), zone=int(r["zone"]),
        residential=r["residential"].strip().lower() in ("y", "yes", "true", "1"),
        actual_lb=Decimal(r["actual_lb"]), billed_lb=Decimal(r["billed_lb"]),
        dims=tuple(Decimal(d) for d in dims) if all(dims) else None,
        base=cents(r["base"]), residential_fee=cents(r["residential_fee"]), fuel=cents(r["fuel"]),
        total=cents(r["total"]))


def load_period(folder: str | Path) -> Period:
    folder = Path(folder)
    totals: dict[tuple[str, str], Decimal] = {}
    for r in _rows(folder / "invoice_totals.csv"):
        key = r["invoice"], r["carrier"]
        totals[key] = totals.get(key, cents(0)) + cents(r["amount"])
    return Period(
        [_shipment(r) for r in _rows(folder / "shipments.csv")],
        [WarehouseLine(r["invoice"], r["account"], r["code"], Decimal(r["units"]), Decimal(r["rate"]),
                       cents(r["amount"])) for r in _rows(folder / "warehouse_charges.csv")],
        {(r["invoice"], r["account"], r["code"]): Decimal(r["units"]) for r in _rows(folder / "wms_units.csv")},
        totals)
