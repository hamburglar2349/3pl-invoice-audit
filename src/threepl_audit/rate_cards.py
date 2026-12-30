"""Read rate cards from a workbook.

A table is a cell reading "Weight (lb)" or "Weight (oz)" with zone numbers to its right, weights
below it and the service name directly above it. Tables can sit anywhere on any sheet, side by side
or stacked. Each weight row means "not over".
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from .config import cents

_CORNER = re.compile(r"\s*weight\s*\((lb|oz)\)\s*", re.I)


class NoRate(LookupError):
    """The card has no price for this service, weight and zone."""


@dataclass(frozen=True)
class Table:
    max_lb: tuple[Decimal, ...]                 # ascending, always pounds
    prices: tuple[dict[int, Decimal], ...]      # zone -> price, one per weight row


class RateCards:
    def __init__(self, tables: dict[str, list[Table]]):
        self._tables = {name: sorted(ts, key=lambda t: t.max_lb[-1]) for name, ts in tables.items()}

    def base(self, service: str, weight_lb: Decimal, zone: int) -> Decimal:
        if service not in self._tables:
            raise NoRate(f"no rate table for {service}")
        for table in self._tables[service]:     # the ounce table first, then pounds
            for limit, row in zip(table.max_lb, table.prices):
                if weight_lb <= limit:
                    if zone not in row:
                        raise NoRate(f"{service}: no price for zone {zone} at {weight_lb} lb")
                    return row[zone]
        raise NoRate(f"{service}: {weight_lb} lb is above the card's heaviest row")


def load_rate_cards(path: str | Path) -> RateCards:
    tables: dict[str, list[Table]] = {}
    book = load_workbook(path, data_only=True)
    for sheet in book.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                corner = _CORNER.fullmatch(cell.value) if isinstance(cell.value, str) else None
                if corner:
                    name, table = _read_table(sheet, cell.row, cell.column, corner.group(1).lower())
                    tables.setdefault(name, []).append(table)
    if not tables:
        raise ValueError(f"{path}: no rate tables found")
    return RateCards(tables)


def _read_table(sheet, top: int, left: int, unit: str) -> tuple[str, Table]:
    title = sheet.cell(top - 1, left).value if top > 1 else None
    if not title:
        raise ValueError(f"{sheet.title}: the table at row {top}, column {left} has no service name above it")
    zones: dict[int, int] = {}
    column = left + 1
    while (value := sheet.cell(top, column).value) is not None:
        zones[column] = int(str(value).lower().replace("zone", "").strip())
        column += 1
    rows = []
    line = top + 1
    while isinstance(weight := sheet.cell(line, left).value, (int, float)):
        pounds = Decimal(str(weight)) / (16 if unit == "oz" else 1)
        prices = {z: cents(v) for c, z in zones.items() if (v := sheet.cell(line, c).value) is not None}
        rows.append((pounds, prices))
        line += 1
    if not zones or not rows:
        raise ValueError(f"{sheet.title}: the {title} table is empty")
    rows.sort(key=lambda r: r[0])
    return str(title).strip(), Table(tuple(r[0] for r in rows), tuple(r[1] for r in rows))
