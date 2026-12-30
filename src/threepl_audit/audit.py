"""The checks. Each one prices a different gap, so findings on a package add up without double counting:

    billed -> card price at the billed weight -> card price at the right weight -> cheapest same-speed service

A package that shouldn't have been billed at all is disputed in full and gets no other finding.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .config import ZERO, Config, Service, cents
from .rate_cards import NoRate, RateCards

CLAIM = "Claim"
INFO = "Informational"
NOT_AUDITED = "Not audited"
INVOICE_LEVEL = "(invoice level)"


@dataclass(frozen=True)
class Shipment:
    invoice: str
    tracking: str
    shipment_id: str
    account: str
    service: str
    ship_date: date
    invoiced_date: date
    zone: int
    residential: bool
    actual_lb: Decimal
    billed_lb: Decimal
    dims: tuple[Decimal, Decimal, Decimal] | None
    base: Decimal
    residential_fee: Decimal
    fuel: Decimal
    total: Decimal


@dataclass(frozen=True)
class WarehouseLine:
    invoice: str
    account: str
    code: str
    units: Decimal
    rate: Decimal
    amount: Decimal


@dataclass(frozen=True)
class Finding:
    tier: str
    code: str
    account: str
    invoice: str
    reference: str      # tracking number, warehouse charge code or carrier
    amount: Decimal
    detail: str


def rating_weight(s: Shipment, service: Service) -> Decimal:
    """Actual weight, or dimensional weight when the service uses it and it is higher."""
    if service.dim_divisor and s.dims:
        length, width, height = s.dims
        return max(s.actual_lb, length * width * height / service.dim_divisor)
    return s.actual_lb


def card_total(s: Shipment, service: Service, cards: RateCards) -> Decimal:
    """What a package should cost on a service: base, residential and fuel."""
    base = cards.base(service.name, rating_weight(s, service), s.zone)
    fee = service.residential_fee if s.residential else ZERO
    return base + fee + cents((base + fee) * service.fuel_pct)


def cheapest(s: Shipment, speed: str, cards: RateCards, config: Config) -> tuple[Decimal, Service] | None:
    priced = []
    for service in config.services.values():
        if service.speed == speed:
            try:
                priced.append((card_total(s, service, cards), service))
            except NoRate:
                continue
    return min(priced, key=lambda p: (p[0], p[1].name)) if priced else None


def duplicate_labels(shipments: list[Shipment]) -> dict[str, str]:
    """Tracking -> first tracking, for a second label on the same package invoiced on a later date.

    Labels invoiced the same day may be separate cartons of one order, so those are left alone.
    """
    groups = defaultdict(list)
    for s in shipments:
        groups[s.shipment_id, s.ship_date, s.actual_lb].append(s)
    found = {}
    for group in groups.values():
        first = min(group, key=lambda s: s.invoiced_date)
        for s in group:
            if s.invoiced_date > first.invoiced_date and s.tracking != first.tracking:
                found[s.tracking] = first.tracking
    return found


def audit_shipments(shipments: list[Shipment], cards: RateCards, config: Config) -> list[Finding]:
    duplicates = duplicate_labels(shipments)
    findings: list[Finding] = []
    for s in shipments:
        findings += _audit_shipment(s, duplicates.get(s.tracking), cards, config)
    return findings


def _audit_shipment(s: Shipment, duplicate_of: str | None, cards: RateCards, config: Config) -> list[Finding]:
    out: list[Finding] = []

    def add(tier: str, code: str, amount: Decimal, detail: str) -> None:
        out.append(Finding(tier, code, s.account, s.invoice, s.tracking, amount, detail))

    def gap(over: str, under: str, delta: Decimal, detail: str) -> None:
        if delta > 0:
            add(CLAIM, over, delta, detail)
        elif delta < 0:
            add(INFO, under, delta, detail)

    account = config.accounts.get(s.account)
    if account and account.bill_to == "customer":
        add(CLAIM, "CUSTOMER_ACCOUNT", s.total, "ships on the customer's carrier account; freight disputed in full")
        return out
    if duplicate_of:
        add(CLAIM, "DUPLICATE_LABEL", s.total, f"second label for {s.shipment_id}; first was {duplicate_of}")
        return out

    service = config.services.get(s.service)
    if service is None:
        add(NOT_AUDITED, "UNKNOWN_SERVICE", s.total, f"{s.service} is not in the config")
        return out
    try:
        at_billed = cards.base(service.name, s.billed_lb, s.zone)
        at_right = cards.base(service.name, rating_weight(s, service), s.zone)
    except NoRate as error:
        add(NOT_AUDITED, "NO_RATE", s.total, str(error))
        return out

    fee = service.residential_fee if s.residential else ZERO
    fuel = cents((at_right + fee) * service.fuel_pct)
    gap("BASE_OVER", "BASE_UNDER", s.base - at_billed, f"billed {s.base}, card {at_billed}")
    gap("WEIGHT_OVER", "WEIGHT_UNDER", at_billed - at_right,
        f"billed at {s.billed_lb} lb, should rate at {rating_weight(s, service):.2f} lb")
    gap("RESIDENTIAL_OVER", "RESIDENTIAL_UNDER", s.residential_fee - fee, f"billed {s.residential_fee}, card {fee}")
    gap("FUEL_OVER", "FUEL_UNDER", s.fuel - fuel, f"billed {s.fuel}, {service.fuel_pct:.2%} of correct charges is {fuel}")
    gap("TOTAL_OVER", "TOTAL_UNDER", s.total - (s.base + s.residential_fee + s.fuel), "total differs from its parts")

    if account is None:
        add(NOT_AUDITED, "UNKNOWN_ACCOUNT", ZERO, "card checks ran; no policy for this account, so no rate shopping")
    elif account.rate_shop:
        best = cheapest(s, service.speed, cards, config)
        saving = card_total(s, service, cards) - best[0] if best else ZERO
        if saving > 0:
            add(CLAIM, "CHEAPER_SERVICE", saving, f"{service.name} used; {best[1].name} was {best[0]}")
    return out


def audit_warehouse(lines: list[WarehouseLine], wms_units: dict[tuple[str, str, str], Decimal],
                    config: Config) -> list[Finding]:
    """Check each charge's rate against the contract and its units against the warehouse system's count."""
    out = []
    for line in lines:
        def add(tier: str, code: str, amount: Decimal, detail: str) -> None:
            out.append(Finding(tier, code, line.account, line.invoice, line.code, amount, detail))

        rate = config.warehouse_rates.get(line.code)
        if rate is None:
            add(NOT_AUDITED, "NO_CONTRACT_RATE", line.amount, "charge code is not in the contract rates")
            continue
        extended = cents(line.units * line.rate)
        at_contract = cents(line.units * rate)
        checks = [("LINE_MATH", line.amount - extended, f"billed {line.amount}, units x rate is {extended}"),
                  ("RATE", extended - at_contract, f"billed {line.rate} a unit, contract {rate}")]
        counted = wms_units.get((line.invoice, line.account, line.code))
        if counted is None:
            add(NOT_AUDITED, "NO_UNIT_COUNT", ZERO, "rate checked; no warehouse count to check units against")
        else:
            checks.append(("UNITS", at_contract - cents(counted * rate), f"billed {line.units} units, counted {counted}"))
        for code, delta, detail in checks:
            if delta:
                add(CLAIM if delta > 0 else INFO, f"{code}_{'OVER' if delta > 0 else 'UNDER'}", delta, detail)
    return out


def reconcile_invoice(totals: dict[tuple[str, str], Decimal], shipments: list[Shipment],
                      config: Config) -> list[Finding]:
    """Compare the invoice's carrier totals with the shipment detail that is meant to support them."""
    detail: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    for s in shipments:
        service = config.services.get(s.service)
        detail[s.invoice, service.carrier if service else s.service] += s.total
    out = []
    for invoice, carrier in sorted(set(totals) | set(detail)):
        billed, supported = totals.get((invoice, carrier), ZERO), detail.get((invoice, carrier), ZERO)
        if billed != supported:
            over = billed > supported
            out.append(Finding(CLAIM if over else INFO, "INVOICE_OVER_DETAIL" if over else "INVOICE_UNDER_DETAIL",
                               INVOICE_LEVEL, invoice, carrier, billed - supported,
                               f"invoice says {billed}, shipment detail supports {supported}"))
    return out
