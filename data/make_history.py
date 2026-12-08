"""Synthetic ledger history: twelve months of bills already posted, per vendor, with each line's GL account.
Some lines were recoded by a reviewer (corrected_by); the service learns its GL suggestions from them.
Deterministic: run it again and the file is the same."""
import json
import random
from pathlib import Path

rnd = random.Random(20261120)
MONTHS = [f"{y}-{m:02d}" for y, m in [(2025, 11), (2025, 12)] + [(2026, m) for m in range(1, 11)]]

# vendor: (typical total range in cents, [(description, gl)], [(description, gl, corrected_by, month index)])
PLAN = {
    "V-01": ((88000, 142000), [("Green coffee, Brazil Cerrado 60kg", "5000"), ("Green coffee, Colombia Huila 60kg", "5000")], []),
    "V-02": ((72000, 128000), [("Kraft bags with valve, 12 oz (case)", "5100"), ("Round labels, 2 in (roll)", "5100")],
             [("Pallet delivery charge", "6100", "dana", 3), ("Freight surcharge, rush order", "6100", "tom", 8)]),
    "V-03": ((52000, 91000), [("Whole milk, 5 gal", "5000"), ("Oat base, 5 gal", "5000")], []),
    "V-04": ((121000, 186000), [("LTL freight Newark to Portland", "6100"), ("Liftgate delivery", "6100")], []),
    "V-05": ((1850000, 1850000), [("Rent, 410 Foundry Row", "6200")], []),
    "V-06": ((54000, 71000), [("Electric service", "6300"), ("Basic charge", "6300")], []),
    "V-07": ((420000, 420000), [("Managed IT", "6400")], [("Laptops, 14 in", "1500", "dana", 5)]),
    "V-09": ((112000, 128000), [("Cafe and roastery cleaning", "6500"), ("Floor stripping and wax", "6500")], []),
    "V-10": ((60000, 240000), [("Campaign design", "6600"), ("Newsletter production", "6600")], []),
    "V-11": ((238500, 238500), [("General liability, monthly", "6700"), ("Property cover, monthly", "6700")], []),
    "V-13": ((30000, 140000), [("Espresso machine group head rebuild", "6800"), ("Cooler door gasket", "6800"), ("Labor", "6800")],
             [("Reach-in cooler compressor replacement", "1500", "dana", 2), ("Ice machine compressor", "1500", "dana", 6),
              ("Walk-in freezer compressor, installed", "1500", "tom", 9)]),
}


def main():
    bills = []
    for vid, ((lo, hi), lines, fixes) in PLAN.items():
        for i, month in enumerate(MONTHS):
            if vid == "V-10" and i % 3:  # marketing bills come quarterly
                continue
            total = lo if lo == hi else rnd.randrange(lo, hi, 5)
            picked = [lines[k % len(lines)] for k in range(1 + (i % len(lines)))]
            fix = [f for f in fixes if f[3] == i]
            ls = [{"description": f"{d}, {month}" if vid in ("V-05", "V-06", "V-07") else d, "gl": g, "corrected_by": None} for d, g in picked]
            ls += [{"description": d, "gl": g, "corrected_by": who} for d, g, who, _ in fix]
            share = total // len(ls)
            for k, l in enumerate(ls):
                l["amount"] = share if k < len(ls) - 1 else total - share * (len(ls) - 1)
            bills.append({"vendor": vid, "month": month, "total": total, "lines": ls})
    Path(__file__).with_name("history.json").write_text(json.dumps(bills, indent=1) + "\n")
    print(len(bills), "past bills")


if __name__ == "__main__":
    main()
