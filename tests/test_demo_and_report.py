import csv
from decimal import Decimal

import pytest

from threepl_audit.audit import CLAIM
from threepl_audit.cli import main, run_audit
from threepl_audit.demo import build_demo


@pytest.mark.parametrize("seed", [1, 7, 42])
def test_audit_finds_exactly_the_planted_errors(tmp_path, seed):
    build_demo(tmp_path, seed=seed)
    with (tmp_path / "planted_errors.csv").open(encoding="utf-8") as handle:
        planted = sorted((r["account"], r["reference"], r["code"], Decimal(r["amount"])) for r in csv.DictReader(handle))
    _, findings, _ = run_audit(tmp_path)
    assert sorted((f.account, f.reference, f.code, f.amount) for f in findings) == planted
    assert {f.tier for f in findings} == {CLAIM}


def test_account_pages_do_not_mention_other_accounts(tmp_path):
    main(["demo", str(tmp_path / "d")])
    main(["run", str(tmp_path / "d"), "--out", str(tmp_path / "r")])
    accounts = ["Web Store", "Marketplace", "Sample Orders", "Retailer North", "Retailer South"]
    for account in accounts:
        page = (tmp_path / "r" / f"{account.lower().replace(' ', '-')}.html").read_text(encoding="utf-8")
        assert account in page
        assert not [other for other in accounts if other != account and other in page]
    assert (tmp_path / "r" / "audit.xlsx").exists()
