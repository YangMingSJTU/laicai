"""Synthetic complete query batches; not source IO or live coverage evidence."""

from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace

from stock_distribution_query_support import change_row, query_documents

from laicai.market import stock_distribution_queries as storage
from laicai.market.models import Instrument
from laicai.market.providers.stock_distribution_query import parse_query


def query_batch(*, seconds=0, changed=False, total=9):
    parts = query_documents(total)
    for name in ("started_at", "completed_at", "now"):
        parts[name] += timedelta(seconds=seconds)
    for document in parts["documents"]:
        document["received_at"] += timedelta(seconds=seconds)
    if changed:
        for index in (0, len(parts["documents"]) // 2):
            change_row(parts, index, lambda row: row.update(A_BEFR_TAX_DIV="2.50000"))
    return parse_query(**parts)


def identity():
    return SimpleNamespace(
        id="XSHG:600519",
        symbol="600519",
        venue="XSHG",
        name="贵州茅台",
        asset_type="stock",
        currency="CNY",
        timezone="Asia/Shanghai",
        verification_status="unverified",
        capabilities={
            key: {
                "status": "disabled" if key != "profile" else "not_connected",
                "reason_code": "SYNTHETIC_PENDING",
                "reason": "Synthetic fixture",
            }
            for key in ("profile", "daily_bars", "distributions", "research", "simulation")
        },
    )


def snapshot(batch, *, recorded_at=None):
    return storage.StockDistributionQuerySnapshot(
        id=batch.semantic_digest,
        instrument_id=batch.instrument_id,
        started_at=batch.started_at,
        completed_at=batch.completed_at,
        recorded_at=recorded_at or batch.completed_at + timedelta(seconds=1),
        payload=batch.model_dump(mode="json"),
    )


def receipt(batch, *, ordinal=1, recorded_at=None):
    return storage.StockDistributionQueryReceipt(
        id=batch.receipt_digest,
        snapshot_id=batch.semantic_digest,
        instrument_id=batch.instrument_id,
        ordinal=ordinal,
        started_at=batch.started_at,
        completed_at=batch.completed_at,
        recorded_at=recorded_at or batch.completed_at + timedelta(seconds=1),
        payload=batch.model_dump(mode="json"),
    )


class MemorySession:
    """Only the explicit statement subset; unexpected IO fails the test."""

    no_autoflush = nullcontext()

    def __init__(self):
        self.identity = identity()
        self.rows = {}
        self.operations = []

    def get_bind(self):
        return SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database="laicai_test_distribution"))
        )

    def add_history(self, batch, *, ordinal=1, recorded_at=None):
        self.rows.setdefault(
            (storage.StockDistributionQuerySnapshot, batch.semantic_digest),
            snapshot(batch, recorded_at=recorded_at),
        )
        self.rows[(storage.StockDistributionQueryReceipt, batch.receipt_digest)] = receipt(
            batch, ordinal=ordinal, recorded_at=recorded_at
        )

    def get(self, model, identifier):
        self.operations.append(("get", model.__name__, identifier))
        if model is Instrument:
            return self.identity if identifier == self.identity.id else None
        return self.rows.get((model, identifier))

    def scalar(self, statement):
        source = str(statement)
        self.operations.append(("select", source))
        if source == "SELECT current_database()":
            return "laicai_test_distribution"
        entity = statement.column_descriptions[0]["entity"]
        if entity is Instrument:
            return self.identity
        rows = [row for (model, _), row in self.rows.items() if model is entity]
        if entity is storage.StockDistributionQueryReceipt:
            ordinal = statement.compile().params.get("ordinal_1")
            if ordinal is not None:
                return next((row for row in rows if row.ordinal == ordinal), None)
            return max(rows, key=lambda row: row.ordinal) if rows else None
        if entity is storage.StockDistributionQuerySnapshot:
            return rows[0].id if rows else None
        raise AssertionError("UNEXPECTED_OFFLINE_SELECT")

    def execute(self, statement):
        self.operations.append(("insert", statement.table.name))
        models = (storage.StockDistributionQuerySnapshot, storage.StockDistributionQueryReceipt)
        model = next(model for model in models if model.__tablename__ == statement.table.name)
        values = statement.compile().params
        assert (model, values["id"]) not in self.rows
        self.rows[(model, values["id"])] = model(**values)
