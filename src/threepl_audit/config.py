"""The contract as data: services, account policies and warehouse rates, read from one TOML file."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def cents(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Service:
    name: str                       # matches the shipment file and the rate-card table title
    carrier: str
    speed: str                      # only services with the same speed are compared
    fuel_pct: Decimal = Decimal(0)
    residential_fee: Decimal = ZERO
    dim_divisor: Decimal | None = None


@dataclass(frozen=True)
class Account:
    name: str
    bill_to: str = "shipper"        # "shipper", or "customer" when freight belongs on the customer's own account
    rate_shop: bool = True          # False when the customer's routing guide dictates the service


@dataclass(frozen=True)
class Config:
    title: str
    note: str
    services: dict[str, Service]
    accounts: dict[str, Account]
    warehouse_rates: dict[str, Decimal]


def load_config(path: str | Path) -> Config:
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal)
    services = {}
    for name, s in raw["services"].items():
        divisor = s.get("dim_divisor")
        services[name] = Service(name, s["carrier"], s["speed"], Decimal(s.get("fuel_pct", 0)),
                                 cents(s.get("residential_fee", 0)), Decimal(divisor) if divisor else None)
    accounts = {}
    for name, a in raw["accounts"].items():
        account = Account(name, a.get("bill_to", "shipper"), a.get("rate_shop", True))
        if account.bill_to not in ("shipper", "customer"):
            raise ValueError(f"account {name!r}: bill_to must be 'shipper' or 'customer'")
        accounts[name] = account
    report = raw.get("report", {})
    return Config(report.get("title", "3PL invoice audit"), report.get("note", ""), services, accounts,
                  {code: Decimal(rate) for code, rate in raw.get("warehouse_rates", {}).items()})
