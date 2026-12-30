"""Prices here are worked out by hand from a tiny card, independently of the demo generator."""
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import pytest
from openpyxl import Workbook

from threepl_audit.audit import (CLAIM, INFO, NOT_AUDITED, Shipment, WarehouseLine, audit_shipments, audit_warehouse,
                                 reconcile_invoice)
from threepl_audit.config import Account, Config, Service
from threepl_audit.rate_cards import NoRate, load_rate_cards

CONFIG = Config("t", "", {
    "Alpha": Service("Alpha", "A", "ground", D("0.10"), D("2.00"), D(100)),
    "Beta": Service("Beta", "B", "ground"),
    "Rush": Service("Rush", "B", "two-day"),
}, {"Shop": Account("Shop"), "Guide": Account("Guide", rate_shop=False), "Collect": Account("Collect", "customer")},
    {"PICK": D("0.50")})


@pytest.fixture
def cards(tmp_path):
    book = Workbook()
    ws = book.active
    grid = [["Alpha", None, None, None, "Beta", None, None],
            ["Weight (lb)", "Zone 2", "Zone 3", None, "Weight (oz)", 2, 3],
            [1, 5, 6, None, 8, 3, 4],
            [5, 10, 11, None, 16, 4, 5],
            [None] * 7,
            [None, None, None, None, "Beta", None, None],
            ["Rush", None, None, None, "Weight (lb)", 2, 3],
            ["Weight (lb)", 2, 3, None, 5, 20, 21],
            [5, 1, 1]]
    for row in grid:
        ws.append(row)
    book.save(tmp_path / "cards.xlsx")
    return load_rate_cards(tmp_path / "cards.xlsx")


# 3 lb, zone 2, residential on Alpha: 10.00 base + 2.00 residential + 10% fuel = 13.20
GOOD = Shipment("I1", "T1", "S1", "Shop", "Alpha", date(2030, 1, 1), date(2030, 1, 3), 2, True, D(3), D(3), None,
                D("10.00"), D("2.00"), D("1.20"), D("13.20"))


def found(cards, *shipments):
    return [(f.tier, f.code, f.amount) for f in audit_shipments(list(shipments), cards, CONFIG)]


def test_card_layout_and_units(cards):
    assert cards.base("Alpha", D("1.01"), 3) == D("11.00")
    assert cards.base("Beta", D("0.5"), 2) == D("3.00")      # 8 oz row
    assert cards.base("Beta", D("1.5"), 2) == D("20.00")     # past the ounce table, into pounds
    with pytest.raises(NoRate):
        cards.base("Alpha", D(6), 2)
    with pytest.raises(NoRate):
        cards.base("Alpha", D(1), 7)


def test_correct_package_has_no_findings(cards):
    assert found(cards, GOOD) == []


@pytest.mark.parametrize("changes, expected", [
    ({"base": D("11.00"), "total": D("14.20")}, (CLAIM, "BASE_OVER", D("1.00"))),
    ({"base": D("9.00"), "total": D("12.20")}, (INFO, "BASE_UNDER", D("-1.00"))),
    ({"fuel": D("1.50"), "total": D("13.50")}, (CLAIM, "FUEL_OVER", D("0.30"))),
    ({"residential_fee": D("2.50"), "total": D("13.70")}, (CLAIM, "RESIDENTIAL_OVER", D("0.50"))),
    ({"total": D("15.20")}, (CLAIM, "TOTAL_OVER", D("2.00"))),
    ({"account": "Collect"}, (CLAIM, "CUSTOMER_ACCOUNT", D("13.20"))),
    ({"account": "New"}, (NOT_AUDITED, "UNKNOWN_ACCOUNT", D("0.00"))),
    ({"service": "Gamma"}, (NOT_AUDITED, "UNKNOWN_SERVICE", D("13.20"))),
    ({"zone": 9}, (NOT_AUDITED, "NO_RATE", D("13.20"))),
])
def test_one_error_gives_one_finding(cards, changes, expected):
    assert found(cards, replace(GOOD, **changes)) == [expected]


def test_inflated_weight(cards):
    light = replace(GOOD, account="Guide", actual_lb=D(1), fuel=D("0.70"), total=D("12.70"))
    assert found(cards, light) == [(CLAIM, "WEIGHT_OVER", D("5.00"))]


def test_dimensional_weight_is_legitimate(cards):
    boxy = replace(GOOD, account="Guide", actual_lb=D(1), dims=(D(10), D(10), D(3)))     # 300 / 100 = 3 lb
    assert found(cards, boxy) == []


def test_rate_shopping_stays_in_speed_and_respects_routing_guides(cards):
    # 0.5 lb on Alpha is 5 + 2 + 0.70 = 7.70; Beta is 3.00. Rush is another speed.
    small = replace(GOOD, actual_lb=D("0.5"), billed_lb=D("0.5"), base=D("5.00"), fuel=D("0.70"), total=D("7.70"))
    assert found(cards, small) == [(CLAIM, "CHEAPER_SERVICE", D("4.70"))]
    assert found(cards, replace(small, account="Guide")) == []


def test_duplicate_needs_a_later_invoice_date(cards):
    second = replace(GOOD, tracking="T2")
    assert found(cards, GOOD, second) == []
    assert found(cards, GOOD, replace(second, invoiced_date=date(2030, 1, 9))) == [
        (CLAIM, "DUPLICATE_LABEL", D("13.20"))]


def test_warehouse_rate_and_units_add_up_without_overlap():
    line = WarehouseLine("I1", "Shop", "PICK", D(110), D("0.60"), D("66.00"))
    result = audit_warehouse([line], {("I1", "Shop", "PICK"): D(100)}, CONFIG)
    assert [(f.code, f.amount) for f in result] == [("RATE_OVER", D("11.00")), ("UNITS_OVER", D("5.00"))]
    assert sum(f.amount for f in result) == line.amount - D(100) * D("0.50")


def test_missing_warehouse_inputs_are_never_reported_as_passed():
    lines = [WarehouseLine("I1", "Shop", "PICK", D(1), D("0.50"), D("0.50")),
             WarehouseLine("I1", "Shop", "MYSTERY", D(1), D(9), D("9.00"))]
    assert [(f.tier, f.code) for f in audit_warehouse(lines, {}, CONFIG)] == [
        (NOT_AUDITED, "NO_UNIT_COUNT"), (NOT_AUDITED, "NO_CONTRACT_RATE")]


def test_invoice_reconciliation():
    result = reconcile_invoice({("I1", "A"): D("20.00"), ("I1", "B"): D("5.00")}, [GOOD], CONFIG)
    assert [(f.reference, f.amount) for f in result] == [("A", D("6.80")), ("B", D("5.00"))]
