import json
from datetime import date

from docintake import doctypes
from docintake.data import ROOT, master


def test_each_new_document_routes_as_expected():
    m = master()
    for d in json.loads((ROOT / "data" / "docs" / "other.json").read_text()):
        r = doctypes.run(d, m, date(2026, 11, 20))
        ids = {c["id"] for c in r["checks"]}
        assert r["status"] == d["want"], d["id"]
        assert set(d["expect"]) <= ids, d["id"]


def test_unclear_text_goes_to_a_person():
    r = doctypes.classify("Hello, please see attached.")
    assert r["type"] is None and not r["sure"]


def test_renewal_window():
    m = master()
    d = {"text": "agreement term governing law liability", "fields": {k: {"value": v} for k, v in dict(effective_date="2025-01-15", term_months=24, auto_renew=True, notice_days=30, liability_cap=50000000, governing_law="Delaware", signed=True).items()}}
    ids = {c["id"] for c in doctypes.check_contract(d, m, date(2026, 12, 20))}
    assert "renewal_missed" in ids
