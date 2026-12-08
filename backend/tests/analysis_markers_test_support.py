"""Detached TEST registrations and original MA rows, never a real market feed."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

from market_summaries_test_support import example
from test_snapshot_pipeline import make_batch

from laicai.market import analysis_markers as views
from laicai.market.catalog import stock_candidate_instrument
from laicai.market.models import Instrument, StrategyVersion
from laicai.research.pipeline import digest, prepare_batch
from laicai.research.strategies import registry, service
from laicai.research.strategies.models import (
    StrategyInstance,
    StrategyRelease,
    StrategyReleaseVisibility,
)


def fixture_case(monkeypatch, *, count=30):
    case = example(count=count, stock=False)
    stock = stock_candidate_instrument().model_copy(
        update={
            "id": "TEST:MARKER_STOCK",
            "symbol": "MARKER_STOCK",
            "venue": "TEST",
            "verification_status": "fixture",
        }
    )
    case.configured[1] = case.identities[1] = stock
    first = case.identities[0]
    case.identities[0] = first.model_copy(
        update={
            "capabilities": {
                **first.capabilities,
                "research": first.capabilities["research"].model_copy(
                    update={"status": "available"}
                ),
            }
        }
    )
    result = prepare_batch(make_batch(first.id, count=count)).result
    case.observation.kind = "backfill" if result.status == "unavailable" else "formal"
    case.observation.id = digest(
        {
            "input_hash": case.snapshot.input_hash,
            "instrument": first.id,
            "kind": case.observation.kind,
        }
    )
    case.observation.ma5, case.observation.ma20 = result.ma5, result.ma20
    case.observation.run_id, case.observation.attempt = "synthetic-marker-run", 1
    case.releases, case.visibility, case.instances, case.versions = [], {}, {}, {}
    original = case.session

    class Session:
        no_autoflush = nullcontext()

        def get_bind(self):
            return original.get_bind()

        def get(self, *args, **kwargs):
            return original.get(*args, **kwargs)

        def scalar(self, query):
            return original.scalar(query)

        def execute(self, query):
            return original.execute(query)

        def scalars(self, query):
            if (
                str(query) == "SELECT version_num FROM alembic_version"
                or query.column_descriptions[0]["entity"] is Instrument
            ):
                return original.scalars(query)
            case.queries.append(("scalars", str(query)))
            entity = query.column_descriptions[0]["entity"]
            if entity is StrategyRelease:
                return case.releases
            if entity is StrategyInstance:
                return list(case.instances.values())
            if entity is StrategyReleaseVisibility:
                return list(case.visibility.values())
            if entity is StrategyVersion:
                return list(case.versions.values())
            raise AssertionError("UNEXPECTED_ANALYSIS_RELATION")

        def __getattr__(self, name):
            return getattr(original, name)

    case.session = Session()
    monkeypatch.setattr(views, "configured_instruments", lambda: case.configured)
    return case


def add_release(
    case, index=1, *, asset=0, archived=False, desired="disabled", version=1, draft=None
):
    identity = case.identities[asset]
    config = {**deepcopy(service.templates()[0]["default_config"]), "instrument_ids": [identity.id]}
    draft = draft or f"00000000-0000-4000-8000-{index:012d}"
    published = case.now - timedelta(days=2)
    row = SimpleNamespace(
        id=f"10000000-0000-4000-8000-{index:012d}",
        draft_id=draft,
        version=version,
        draft_revision=version,
        strategy_version_id=f"strategy:{draft}:v{version}",
        config=config,
        config_hash=digest(config),
        code_hash=registry.CODE_HASH,
        published_at=published,
    )
    case.releases.append(row)
    case.visibility[row.id] = SimpleNamespace(
        release_id=row.id, archived=archived, revision=1, updated_at=published
    )
    case.instances[row.id] = SimpleNamespace(
        release_id=row.id, desired_state=desired, revision=1, updated_at=published
    )
    case.versions[row.strategy_version_id] = SimpleNamespace(
        id=row.strategy_version_id,
        code_hash=row.code_hash,
        parameters=deepcopy(config["parameters"]),
        output_type=config["output_type"],
    )
    return row
