"""Synthetic accounts payable as of Nov 20, 2026: bills already in the ledger and not yet paid, and the cash forecast.
Bills posted from the review desk join them. Deterministic: run it again and the file is the same."""
import json
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
V = json.loads((ROOT / "master.json").read_text())["vendors"]

# vendor, number, invoice date, cents
OPEN = [("V-01", "BH-20377", "2026-10-26", 486000), ("V-01", "BH-20431", "2026-11-13", 1284000), ("V-01", "BH-20466", "2026-11-17", 742500),
        ("V-02", "CP-76981", "2026-10-24", 318400), ("V-02", "CP-77165", "2026-11-13", 527800),
        ("V-03", "RD-6571", "2026-11-06", 214300), ("V-03", "RD-6650", "2026-11-12", 268900), ("V-03", "RD-6702", "2026-11-18", 241700),
        ("V-04", "SF-118052", "2026-11-06", 396000), ("V-04", "SF-118290", "2026-11-12", 455200),
        ("V-07", "MIT-4398", "2026-11-12", 1160000), ("V-09", "CJ-3377", "2026-11-09", 112500),
        ("V-10", "FS-1131", "2026-11-09", 620000), ("V-11", "IC-5540", "2026-10-28", 238500), ("V-13", "WK-1179", "2026-11-03", 87400)]
FLOWS = [("2026-11-23", "Wholesale receipts", 1240000), ("2026-11-25", "Cafe card settlements", 910000), ("2026-11-30", "Payroll", -2860000), ("2026-12-01", "Wholesale receipts", 2180000),
         ("2026-12-03", "Cafe card settlements", 940000), ("2026-12-08", "Wholesale receipts", 1660000), ("2026-12-10", "Cafe card settlements", 960000), ("2026-12-15", "Payroll", -2860000),
         ("2026-12-16", "Wholesale receipts", 2350000), ("2026-12-18", "Cafe card settlements", 1020000)]


def main():
    bills = []
    for i, (v, number, on, cents) in enumerate(OPEN):
        due = (date.fromisoformat(on) + timedelta(days=V[v]["terms"])).isoformat()
        bills.append({"id": f"B-{2201 + i}", "vendor": v, "number": number, "date": on, "due": due, "cents": cents, "currency": V[v]["currency"]})
    out = {"bills": bills, "cash": {"as_of": "2026-11-20", "balance_cents": 7930000, "flows": [{"date": d, "label": l, "cents": c} for d, l, c in FLOWS]}}
    (ROOT / "payables.json").write_text(json.dumps(out, indent=1) + "\n")
    print(len(bills), "open bills")


if __name__ == "__main__":
    main()
