"""Generate a fictional billing period with known errors planted in it.

Every carrier, account, rate and shipment here is invented. `planted_errors.csv` is the answer key.
"""
from __future__ import annotations

import csv
import random
from dataclasses import astuple, fields, replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook

from .audit import Shipment, card_total, cheapest, rating_weight
from .config import ZERO, cents, load_config
from .rate_cards import load_rate_cards

CONFIG = '''# A fictional contract. Every name and rate in this file is invented.
[report]
title = "3PL invoice audit"
note = "Synthetic demo data. All companies, accounts and rates are fictional."

[services."Northline Ground"]
carrier = "Northline"
speed = "ground"
fuel_pct = 0.10
residential_fee = 2.00
dim_divisor = 200

[services."Parcelway Ground"]
carrier = "Parcelway"
speed = "ground"
fuel_pct = 0.12
residential_fee = 1.50
dim_divisor = 200

[services."SwiftPost Saver"]
carrier = "SwiftPost"
speed = "ground"

[services."Northline Two-Day"]
carrier = "Northline"
speed = "two-day"
fuel_pct = 0.15
residential_fee = 2.00
dim_divisor = 200

[services."Parcelway Two-Day"]
carrier = "Parcelway"
speed = "two-day"
fuel_pct = 0.12
residential_fee = 1.50
dim_divisor = 200

[accounts."Web Store"]

[accounts."Marketplace"]

[accounts."Sample Orders"]

[accounts."Retailer North"]     # its routing guide names the service, so no rate shopping
rate_shop = false

[accounts."Retailer South"]     # ships on its own carrier account, so any freight billed is an error
bill_to = "customer"

[warehouse_rates]
PICK = 0.40
PACK = 1.10
PALLET_STORAGE = 15.00
RECEIVING_CARTON = 0.75
'''

# service: (sheet, first column, start, per zone, per lb)
CARD = {
    "Northline Ground": ("Northline", 1, "5.00", "0.40", "0.35"),
    "Northline Two-Day": ("Northline", 10, "11.00", "0.90", "0.80"),
    "Parcelway Ground": ("Parcelway", 1, "5.60", "0.30", "0.30"),
    "Parcelway Two-Day": ("Parcelway", 10, "12.00", "0.80", "0.75"),
    "SwiftPost Saver": ("SwiftPost", 1, "4.20", "0.35", "0.90"),
}
ZONES = range(2, 9)
INVOICE = "DEMO-1001"
START = date(2030, 3, 4)


def _write_cards(path: Path) -> None:
    book = Workbook()
    book.remove(book.active)

    def table(sheet, top: int, left: int, name: str, unit: str, rows: list[tuple[int, Decimal]], zone_step: Decimal):
        sheet.cell(top, left, name)
        sheet.cell(top + 1, left, f"Weight ({unit})")
        for i, zone in enumerate(ZONES, 1):
            sheet.cell(top + 1, left + i, f"Zone {zone}")
        for r, (weight, price) in enumerate(rows, top + 2):
            sheet.cell(r, left, weight)
            for i, zone in enumerate(ZONES, 1):
                sheet.cell(r, left + i, float(cents(price + zone_step * zone)))

    for name, (tab, left, start, per_zone, per_lb) in CARD.items():
        sheet = book[tab] if tab in book.sheetnames else book.create_sheet(tab)
        start, per_zone, per_lb = Decimal(start), Decimal(per_zone), Decimal(per_lb)
        table(sheet, 1, left, name, "lb", [(lb, start + per_lb * lb) for lb in range(1, 51)], per_zone)
        if tab == "SwiftPost":      # light parcels are priced by the ounce, in a second table below
            table(sheet, 55, left, name, "oz", [(oz, Decimal("2.60") + Decimal("0.10") * oz) for oz in (4, 8, 12, 16)],
                  Decimal("0.15"))
    book.save(path)


def _write_csv(path: Path, header: list[str], rows) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def build_demo(folder: str | Path, packages: int = 240, seed: int = 7) -> None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.toml").write_text(CONFIG, encoding="utf-8")
    _write_cards(folder / "rate_cards.xlsx")
    config, cards = load_config(folder / "config.toml"), load_rate_cards(folder / "rate_cards.xlsx")
    rng = random.Random(seed)
    planted: list[tuple[str, str, str, Decimal]] = []

    def priced(s: Shipment) -> Shipment:
        service = config.services[s.service]
        base = cards.base(service.name, rating_weight(s, service), s.zone)
        fee = service.residential_fee if s.residential else ZERO
        fuel = cents((base + fee) * service.fuel_pct)
        return replace(s, base=base, residential_fee=fee, fuel=fuel, total=base + fee + fuel)

    def plant(i: int, code: str, amount: Decimal, **changes) -> None:
        s = replace(shipments[i], **changes)
        shipments[i] = replace(s, total=s.base + s.residential_fee + s.fuel)
        planted.append((s.account, s.tracking, code, amount))

    shipments: list[Shipment] = []
    for n in range(packages):
        account = rng.choices(["Web Store", "Marketplace", "Retailer North", "Sample Orders"], [45, 30, 20, 5])[0]
        light = rng.random() < 0.35
        weight = Decimal(rng.randint(3, 15)) / 16 if light else Decimal(rng.randint(10, 180)) / 10
        side = Decimal(6 if light else rng.choice([10, 12, 14]))
        shipped = START + timedelta(days=rng.randrange(12))
        s = Shipment(INVOICE, f"DEMO{n:06d}", f"ORDER-{n:05d}", account, "Parcelway Ground", shipped,
                     shipped + timedelta(days=3), rng.choice(ZONES), rng.random() < 0.7, weight, weight,
                     (side, side, side), ZERO, ZERO, ZERO, ZERO)
        if config.accounts[account].rate_shop:
            speed = "two-day" if rng.random() < 0.15 else "ground"
            s = replace(s, service=cheapest(s, speed, cards, config)[1].name)
        s = replace(s, billed_lb=rating_weight(s, config.services[s.service]))
        shipments.append(priced(s))

    def pick(count: int, test) -> list[int]:
        used = {tracking for _, tracking, _, _ in planted}
        options = [i for i, s in enumerate(shipments) if s.tracking not in used and test(s)]
        return rng.sample(options, count)

    for i in pick(6, lambda s: True):
        plant(i, "BASE_OVER", Decimal("1.25"), base=shipments[i].base + Decimal("1.25"))
    for i in pick(5, lambda s: 2 < s.billed_lb < 30):
        s = shipments[i]
        heavier = s.billed_lb + 6
        base = cards.base(s.service, heavier, s.zone)
        plant(i, "WEIGHT_OVER", base - s.base, billed_lb=heavier, base=base)
    for i in pick(4, lambda s: not s.residential and config.services[s.service].residential_fee):
        fee = config.services[shipments[i].service].residential_fee
        plant(i, "RESIDENTIAL_OVER", fee, residential_fee=fee)
    for i in pick(5, lambda s: s.fuel > 0):
        plant(i, "FUEL_OVER", Decimal("0.60"), fuel=shipments[i].fuel + Decimal("0.60"))
    for i in pick(12, lambda s: config.accounts[s.account].rate_shop):
        s = shipments[i]
        speed = config.services[s.service].speed
        total, worst = max(((card_total(s, v, cards), v) for v in config.services.values() if v.speed == speed),
                           key=lambda p: p[0])
        moved = priced(replace(s, service=worst.name, billed_lb=rating_weight(s, worst)))
        plant(i, "CHEAPER_SERVICE", total - s.total, service=moved.service, billed_lb=moved.billed_lb,
              base=moved.base, residential_fee=moved.residential_fee, fuel=moved.fuel)
    for i in pick(3, lambda s: True):
        plant(i, "CUSTOMER_ACCOUNT", shipments[i].total, account="Retailer South")
    for n, i in enumerate(pick(2, lambda s: True)):
        s = shipments[i]
        again = replace(s, tracking=f"DEMO{packages + n:06d}", invoiced_date=s.invoiced_date + timedelta(days=5))
        shipments.append(again)
        planted.append((s.account, again.tracking, "DUPLICATE_LABEL", again.total))

    totals: dict[str, Decimal] = {}
    for s in shipments:
        carrier = config.services[s.service].carrier
        totals[carrier] = totals.get(carrier, ZERO) + s.total
    totals["Northline"] += Decimal("18.40")
    planted.append(("(invoice level)", "Northline", "INVOICE_OVER_DETAIL", Decimal("18.40")))

    warehouse, counts = [], []
    for account in ("Web Store", "Marketplace", "Retailer North", "Retailer South"):
        orders = rng.randint(60, 200)
        for code, units in (("PICK", orders * 3), ("PACK", orders), ("PALLET_STORAGE", rng.randint(4, 20)),
                            ("RECEIVING_CARTON", rng.randint(40, 160))):
            rate = billed_rate = config.warehouse_rates[code]
            billed = units
            if (account, code) == ("Marketplace", "RECEIVING_CARTON"):
                billed = units + 24
                planted.append((account, code, "UNITS_OVER", cents(24 * rate)))
            if (account, code) == ("Web Store", "PACK"):
                billed_rate = Decimal("1.25")
                planted.append((account, code, "RATE_OVER", cents(units * billed_rate) - cents(units * rate)))
            warehouse.append((INVOICE, account, code, billed, billed_rate, cents(billed * billed_rate)))
            counts.append((INVOICE, account, code, units))

    names = [f.name for f in fields(Shipment)]
    at = names.index("dims")
    rows = []
    for s in shipments:
        values = ["yes" if v is True else "no" if v is False else v for v in astuple(s)]
        rows.append(values[:at] + list(s.dims) + values[at + 1:])
    _write_csv(folder / "shipments.csv", names[:at] + ["length", "width", "height"] + names[at + 1:], rows)
    _write_csv(folder / "invoice_totals.csv", ["invoice", "carrier", "amount"],
               [(INVOICE, c, a) for c, a in sorted(totals.items())])
    _write_csv(folder / "warehouse_charges.csv", ["invoice", "account", "code", "units", "rate", "amount"], warehouse)
    _write_csv(folder / "wms_units.csv", ["invoice", "account", "code", "units"], counts)
    _write_csv(folder / "planted_errors.csv", ["account", "reference", "code", "amount"], sorted(planted))
