"""Reading values the way they are printed on a document. Money is kept in integer cents."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from functools import lru_cache

MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def money(text) -> int | None:
    """'$1,234.50', '1.234,50', '(45.00)', '-45.00' and '45.00CR' to cents. None if it isn't one amount."""
    if text is None:
        return None
    s = str(text).strip()
    if not re.search(r"[0-9]", s) or re.search(r"[0-9]\s*[A-Za-z]+\s*[0-9]", s):  # '2 x 45.00' and '1e5' are not one number
        return None
    negative = bool(re.search(r"^[-−–]|[-−–]$|^[^0-9]*\(|[\s$€£][-−–][$€£]?[0-9]|(^|[^A-Z])CR([^A-Z]|$)", s.upper()))
    s = re.sub(r"[^0-9.,]", "", s)
    last_dot, last_comma = s.rfind("."), s.rfind(",")
    sep = max(last_dot, last_comma)
    whole, frac = (s[:sep], s[sep + 1:]) if sep >= 0 else (s, "")
    # three digits after the mark are thousands, unless nothing stands before it or the other mark already does thousands
    if len(frac) == 3 and whole not in ("", "0") and ("," if s[sep] == "." else ".") not in whole:
        whole, frac = s, ""
    whole, frac = re.sub(r"[.,]", "", whole) or "0", frac.ljust(3, "0")
    cents = int(whole) * 100 + int(frac[:2]) + (frac[2] >= "5")
    return -cents if negative else cents


def day(text) -> str | None:
    """'11/03/2026' (US), '03.11.2026' (EU), '2026-11-03' and 'Nov 3, 2026' to an ISO date."""
    if not text:
        return None
    s = str(text).strip()
    y = mo = d = None
    m = re.fullmatch(r"([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})", s)
    if m:
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
    m = re.fullmatch(r"([0-9]{1,2})/([0-9]{1,2})/([0-9]{4})", s)
    if m:
        mo, d, y = int(m[1]), int(m[2]), int(m[3])
    m = re.fullmatch(r"([0-9]{1,2})\.([0-9]{1,2})\.([0-9]{4})", s)
    if m:
        d, mo, y = int(m[1]), int(m[2]), int(m[3])
    m = re.fullmatch(r"([A-Za-z]{3})[a-z]*\.? ([0-9]{1,2}),? ([0-9]{4})", s)
    if m and m[1].lower() in MONTHS:
        mo, d, y = MONTHS[m[1].lower()], int(m[2]), int(m[3])
    if y is None or not 1900 <= y <= 2199:
        return None
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


def days_between(a: str, b: str) -> int:
    return (datetime.strptime(b, "%Y-%m-%d") - datetime.strptime(a, "%Y-%m-%d")).days


def norm_number(s) -> str:
    """Invoice numbers compare without punctuation, case or leading zeros, in any script: INV-00418 == inv418."""
    t = "".join(c for c in unicodedata.normalize("NFKC", str(s or "")).lower() if c.isalnum())
    return re.sub(r"(?<![0-9])0+(?=[0-9])", "", t)


def norm_name(s) -> str:
    t = re.sub(r"[^a-z0-9 ]", " ", str(s or "").lower())
    t = re.sub(r"\b(inc|llc|ltd|co|corp|company|sro|s r o)\b", " ", t)
    return " ".join(t.split())


@lru_cache(maxsize=4096)
def similarity(a: str, b: str) -> float:
    """Normalised Levenshtein similarity, 1.0 for identical strings."""
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return 1 - prev[-1] / max(len(a), len(b))


def squash(s) -> str:
    return " ".join(str(s or "").split()).lower()
