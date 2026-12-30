"""Publish the audit: an overview page, one page per account, a workbook and a CSV.

An account's page holds only that account's figures, so it can be shared on its own.
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from dataclasses import astuple, dataclass, field
from decimal import Decimal
from html import escape
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from .audit import CLAIM, INVOICE_LEVEL, NOT_AUDITED, Finding
from .config import ZERO, Config
from .files import Period

LABELS = {
    "BASE_OVER": "Base rate above the card", "BASE_UNDER": "Base rate below the card",
    "WEIGHT_OVER": "Billed weight too high", "WEIGHT_UNDER": "Billed weight too low",
    "RESIDENTIAL_OVER": "Residential fee above the card", "RESIDENTIAL_UNDER": "Residential fee below the card",
    "FUEL_OVER": "Fuel above the contract rate", "FUEL_UNDER": "Fuel below the contract rate",
    "TOTAL_OVER": "Total above its parts", "TOTAL_UNDER": "Total below its parts",
    "CHEAPER_SERVICE": "Cheaper same-speed service available",
    "CUSTOMER_ACCOUNT": "Belongs on the customer's carrier account", "DUPLICATE_LABEL": "Duplicate label",
    "INVOICE_OVER_DETAIL": "Invoice above its shipment detail",
    "INVOICE_UNDER_DETAIL": "Invoice below its shipment detail",
    "RATE_OVER": "Warehouse rate above contract", "RATE_UNDER": "Warehouse rate below contract",
    "UNITS_OVER": "More units billed than counted", "UNITS_UNDER": "Fewer units billed than counted",
    "LINE_MATH_OVER": "Line above units x rate", "LINE_MATH_UNDER": "Line below units x rate",
    "UNKNOWN_SERVICE": "Service not in the config", "NO_RATE": "No price on the card",
    "UNKNOWN_ACCOUNT": "Account not in the config", "NO_CONTRACT_RATE": "No contract rate for the charge",
    "NO_UNIT_COUNT": "No warehouse count to compare",
}


@dataclass
class AccountSummary:
    name: str
    packages: int = 0
    freight: Decimal = ZERO
    warehouse: Decimal = ZERO
    findings: list[Finding] = field(default_factory=list)

    @property
    def billed(self) -> Decimal:
        return self.freight + self.warehouse

    @property
    def claims(self) -> list[Finding]:
        return sorted((f for f in self.findings if f.tier == CLAIM), key=lambda f: (-f.amount, f.reference))

    @property
    def claim(self) -> Decimal:
        return sum((f.amount for f in self.claims), ZERO)

    @property
    def not_audited(self) -> int:
        return sum(f.tier == NOT_AUDITED for f in self.findings)

    @property
    def freight_per_package(self) -> Decimal | None:
        return self.freight / self.packages if self.packages else None


def summarize(period: Period, findings: list[Finding]) -> list[AccountSummary]:
    accounts: dict[str, AccountSummary] = {}

    def of(name: str) -> AccountSummary:
        return accounts.setdefault(name, AccountSummary(name))

    for s in period.shipments:
        of(s.account).packages += 1
        of(s.account).freight += s.total
    for line in period.warehouse:
        of(line.account).warehouse += line.amount
    for f in findings:
        of(f.account).findings.append(f)
    return sorted(accounts.values(), key=lambda a: (a.name == INVOICE_LEVEL, -a.claim, a.name))


def money(value: Decimal | None) -> str:
    if value is None:
        return "–"
    return f"-${-value:,.2f}" if value < 0 else f"${value:,.2f}"


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "account"


STYLE = """
:root{--bg:#fff;--ink:#1b1f24;--dim:#5d6670;--line:#dfe3e8;--bar:#2f6f8f}
@media(prefers-color-scheme:dark){:root{--bg:#14181c;--ink:#e8ebee;--dim:#9aa4ae;--line:#2d343b;--bar:#6fb2d2}}
body{background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif;max-width:960px;margin:0 auto;padding:32px 16px}
h1{font-size:1.75rem;line-height:1.2;margin:0 0 4px}h2{font-size:1.15rem;margin:36px 0 8px}
p{margin:4px 0}.dim{color:var(--dim)}a{color:inherit}.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.94rem}
th,td{text-align:left;padding:7px 14px 7px 0;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--dim);font-weight:500}.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.bar{height:10px;background:var(--bar);min-width:2px}th:has(.wide){width:30%}
"""


def _table(headers: list[str], rows: list[list[str]], numeric: set[int]) -> str:
    def cells(tag: str, values: list[str]) -> str:
        return "".join(f'<{tag}{" class=n" if i in numeric else ""}>{v}</{tag}>' for i, v in enumerate(values))
    body = "".join(f"<tr>{cells('td', r)}</tr>" for r in rows)
    return f'<div class="scroll"><table><thead><tr>{cells("th", headers)}</tr></thead><tbody>{body}</tbody></table></div>'


def _page(title: str, config: Config, body: str) -> str:
    note = f'<p class="dim">{escape(config.note)}</p>' if config.note else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>'
            f"<style>{STYLE}</style></head><body><h1>{escape(title)}</h1>{note}{body}</body></html>\n")


def _by_reason(claims: list[Finding]) -> str:
    totals: dict[str, Decimal] = {}
    counts: Counter = Counter()
    for f in claims:
        totals[f.code] = totals.get(f.code, ZERO) + f.amount
        counts[f.code] += 1
    largest = max(totals.values(), default=Decimal(1))
    rows = [[escape(LABELS.get(code, code)), str(counts[code]), money(total),
             f'<div class="bar" style="width:{total / largest * 100:.0f}%"></div>']
            for code, total in sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))]
    return _table(["Reason", "Lines", "Claim", '<span class="wide"></span>'], rows, {1, 2})


def _overview(accounts: list[AccountSummary], config: Config) -> str:
    claim, billed = sum((a.claim for a in accounts), ZERO), sum((a.billed for a in accounts), ZERO)
    rows = []
    for a in accounts:
        name = escape(a.name) if a.name == INVOICE_LEVEL else f'<a href="{slug(a.name)}.html">{escape(a.name)}</a>'
        rows.append([name, f"{a.packages:,}", money(a.freight), money(a.freight_per_package), money(a.warehouse),
                     money(a.claim), str(a.not_audited)])
    body = (f"<p>{money(claim)} to dispute on {money(billed)} of itemized charges.</p><h2>By account</h2>"
            + _table(["Account", "Packages", "Freight", "Per package", "Warehouse", "Claim", "Not audited"], rows,
                     set(range(1, 7)))
            + "<h2>Why</h2>" + _by_reason([f for a in accounts for f in a.claims]))
    return _page(config.title, config, body)


def _account_page(a: AccountSummary, config: Config) -> str:
    body = (f"<p>{money(a.claim)} to dispute on {money(a.billed)} billed: {a.packages:,} packages, "
            f"{money(a.freight)} freight and {money(a.warehouse)} warehouse charges.</p>")
    if a.claims:
        body += "<h2>Why</h2>" + _by_reason(a.claims) + "<h2>Lines to dispute</h2>" + _table(
            ["Invoice", "Reference", "Reason", "Claim", "Detail"],
            [[escape(f.invoice), escape(f.reference), escape(LABELS.get(f.code, f.code)), money(f.amount),
              escape(f.detail)] for f in a.claims], {3})
    open_items = [f for f in a.findings if f.tier == NOT_AUDITED]
    if open_items:
        body += "<h2>Not audited</h2>" + _table(
            ["Reference", "Reason", "Billed", "Detail"],
            [[escape(f.reference), escape(LABELS.get(f.code, f.code)), money(f.amount), escape(f.detail)]
             for f in open_items], {2})
    return _page(a.name, config, body)


def _workbook(path: Path, accounts: list[AccountSummary], findings: list[Finding]) -> None:
    book = Workbook()
    book.remove(book.active)

    def sheet(title: str, header: list[str], rows) -> None:
        ws = book.create_sheet(title)
        for r, row in enumerate([header, *rows], 1):
            for c, value in enumerate(row, 1):
                cell = ws.cell(r, c, value)
                if isinstance(value, str):
                    cell.data_type = "s"        # invoice text is never a formula
                elif isinstance(value, Decimal):
                    cell.number_format = "#,##0.00"
                if r == 1:
                    cell.font = Font(bold=True)
        ws.freeze_panes = "A2"
        for c in range(1, len(header) + 1):
            ws.column_dimensions[get_column_letter(c)].width = 22

    sheet("By account", ["Account", "Packages", "Freight", "Warehouse", "Claim", "Not audited"],
          [(a.name, a.packages, a.freight, a.warehouse, a.claim, a.not_audited) for a in accounts])
    sheet("Findings", ["Tier", "Code", "Account", "Invoice", "Reference", "Amount", "Detail"],
          [astuple(f) for f in findings])
    book.save(path)


def publish(folder: str | Path, period: Period, findings: list[Finding], config: Config) -> list[AccountSummary]:
    accounts = summarize(period, findings)
    pages = {f"{slug(a.name)}.html": a for a in accounts if a.name != INVOICE_LEVEL}
    if len(pages) != sum(a.name != INVOICE_LEVEL for a in accounts) or "index.html" in pages:
        raise ValueError("two accounts would share one page name; rename one of them")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(_overview(accounts, config), encoding="utf-8")
    for name, account in pages.items():
        (folder / name).write_text(_account_page(account, config), encoding="utf-8")
    _workbook(folder / "audit.xlsx", accounts, findings)
    with (folder / "findings.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["tier", "code", "account", "invoice", "reference", "amount", "detail"])
        writer.writerows(astuple(f) for f in findings)
    return accounts
