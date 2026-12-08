"""Synthetic source bytes for contract tests; never network or production approval."""

import base64
import hashlib
from dataclasses import replace
from datetime import UTC, datetime

from laicai.market import exchange_schedule_collection as collection
from laicai.market import exchange_schedule_contract as contract

NOW = datetime(2026, 10, 24, 1, tzinfo=UTC)


def synthetic_payload(monkeypatch):
    bodies = {source.kind: f"TEST:{source.kind}".encode() for source in contract.SOURCES}
    sources = tuple(
        replace(
            source,
            sha256=hashlib.sha256(bodies[source.kind]).hexdigest(),
            byte_length=len(bodies[source.kind]),
        )
        for source in contract.SOURCES
    )
    monkeypatch.setattr(contract, "SOURCES", sources)
    monkeypatch.setattr(collection, "SOURCES", sources)
    return {
        "contract": contract.CONTRACT,
        "documents": [
            {
                "kind": source.kind,
                "url": source.url,
                "sha256": source.sha256,
                "byte_length": source.byte_length,
                "received_at": NOW.isoformat(),
                "body_base64": base64.b64encode(bodies[source.kind]).decode(),
            }
            for source in sources
        ],
    }
