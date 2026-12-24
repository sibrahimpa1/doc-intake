"""The synthetic world: vendor master, POs, policy, the document corpus and sample readings."""
from __future__ import annotations

import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def master() -> dict:
    return json.loads((ROOT / "data" / "master.json").read_text())


def payables() -> dict:
    return json.loads((ROOT / "data" / "payables.json").read_text())


def corpus() -> list:
    return json.loads((ROOT / "data" / "docs" / "corpus.json").read_text())


def recording(doc_id: str) -> dict:
    return json.loads((ROOT / "readings" / f"{doc_id}.json").read_text())


class CannotExtract(Exception):
    """The model can't read this document, and trying again won't help."""


FIELDS = ("vendor_name", "tax_id", "invoice_number", "invoice_date", "due_date", "po_number", "currency", "subtotal", "tax", "shipping", "total", "bank_account")


def blank(doc_id: str) -> dict:
    """An empty reading: every required field is missing, so a person keys the document in."""
    return {"id": doc_id, "model": "none: manual entry", "doc_type": "invoice", "fields": {k: {"value": None, "evidence": None, "confidence": 1.0} for k in FIELDS}, "lines": []}


class ReplayExtractor:
    """Sample readings generated with the documents, so the demo and CI need no API key. An uploaded sample is found by its content."""
    name = "sample reading"

    def extract(self, doc: dict) -> dict:
        known = doc["id"] if (ROOT / "readings" / f"{doc['id']}.json").exists() else next((d["id"] for d in corpus() if d["sha256"] == doc.get("sha256")), None)
        if not known:
            raise CannotExtract("No sample reading for this file")
        return {**copy.deepcopy(recording(known)), "id": doc["id"]}
