from __future__ import annotations

import argparse
from pathlib import Path

from .audit import Finding, audit_shipments, audit_warehouse, reconcile_invoice
from .config import ZERO, Config, load_config
from .demo import build_demo
from .files import Period, load_period
from .rate_cards import load_rate_cards
from .report import money, publish


def run_audit(folder: str | Path) -> tuple[Period, list[Finding], Config]:
    folder = Path(folder)
    config, period = load_config(folder / "config.toml"), load_period(folder)
    cards = load_rate_cards(folder / "rate_cards.xlsx")
    findings = (audit_shipments(period.shipments, cards, config)
                + audit_warehouse(period.warehouse, period.wms_units, config)
                + reconcile_invoice(period.invoice_totals, period.shipments, config))
    return period, findings, config


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="threepl-audit", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="write a fictional billing period to audit")
    demo.add_argument("folder")
    run = commands.add_parser("run", help="audit a billing period and publish the report")
    run.add_argument("folder")
    run.add_argument("--out", default="out")
    args = parser.parse_args(argv)
    if args.command == "demo":
        build_demo(args.folder)
        print(f"Demo billing period written to {args.folder}")
        return
    accounts = publish(args.out, *run_audit(args.folder))
    for a in accounts:
        print(f"{a.name:<18}{money(a.billed):>12} billed {money(a.claim):>10} to dispute")
    print(f"{'Total':<18}{money(sum((a.billed for a in accounts), ZERO)):>12} billed "
          f"{money(sum((a.claim for a in accounts), ZERO)):>10} to dispute")
    print(f"Report: {Path(args.out) / 'index.html'}")
