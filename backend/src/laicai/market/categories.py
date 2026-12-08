"""Explicit browsing membership; categories never infer identity or permissions."""

import re
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Response

from laicai.market import catalog
from laicai.market.schemas import InstrumentSummary, MarketCategoryList, MarketCategorySummary

CORE_CATEGORY_IDS = ("a-shares", "hong-kong", "us", "metals")
_CATEGORY_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_IDENTITY_PART = re.compile(r"[A-Z0-9][A-Z0-9._-]*")


@dataclass(frozen=True)
class MarketCategory:
    id: str
    label: str
    description: str
    instrument_ids: tuple[str, ...] = ()
    visible: bool = True


class CategoryConfigurationUnavailable(Exception):
    """Malformed configuration must not look like a valid empty category."""


def configured_categories() -> list[MarketCategory]:
    return [
        MarketCategory(
            "a-shares",
            "A 股",
            "中国内地上市品种",
            (catalog.CANDIDATE_ID, catalog.STOCK_CANDIDATE_ID),
        ),
        MarketCategory("hong-kong", "港股", "香港上市品种"),
        MarketCategory("us", "美股", "美国上市品种"),
        MarketCategory("metals", "贵金属", "贵金属主题及相关上市品种"),
    ]


def visible_categories(
    instruments: list[InstrumentSummary] | None = None,
) -> list[MarketCategorySummary]:
    """Validate the complete explicit registry before publishing its visible subset."""
    instruments = catalog.configured_instruments() if instruments is None else instruments
    if not isinstance(instruments, (list, tuple)):
        raise CategoryConfigurationUnavailable
    identities: set[str] = set()
    for instrument in instruments:
        if (
            not isinstance(instrument, InstrumentSummary)
            or not isinstance(instrument.id, str)
            or len(instrument.id) > 64
            or not isinstance(instrument.venue, str)
            or not isinstance(instrument.symbol, str)
            or not _IDENTITY_PART.fullmatch(instrument.venue)
            or not _IDENTITY_PART.fullmatch(instrument.symbol)
            or instrument.id != f"{instrument.venue}:{instrument.symbol}"
            or instrument.id in identities
        ):
            raise CategoryConfigurationUnavailable
        identities.add(instrument.id)
    configured = configured_categories()
    if not isinstance(configured, (list, tuple)):
        raise CategoryConfigurationUnavailable
    seen: set[str] = set()
    visible: list[MarketCategorySummary] = []
    for category in configured:
        if (
            not isinstance(category, MarketCategory)
            or not isinstance(category.id, str)
            or len(category.id) > 64
            or not _CATEGORY_ID.fullmatch(category.id)
            or category.id in seen
            or not isinstance(category.label, str)
            or not category.label.strip()
            or not isinstance(category.description, str)
            or not category.description.strip()
            or type(category.visible) is not bool
            or not isinstance(category.instrument_ids, tuple)
            or any(not isinstance(member, str) for member in category.instrument_ids)
            or len(set(category.instrument_ids)) != len(category.instrument_ids)
            or any(member not in identities for member in category.instrument_ids)
            or (category.id in CORE_CATEGORY_IDS and not category.visible)
        ):
            raise CategoryConfigurationUnavailable
        seen.add(category.id)
        if category.visible:
            visible.append(
                MarketCategorySummary(
                    id=category.id,
                    label=category.label,
                    description=category.description,
                    instrument_ids=list(category.instrument_ids),
                )
            )
    if not set(CORE_CATEGORY_IDS).issubset(seen):
        raise CategoryConfigurationUnavailable
    return visible


def category_error() -> HTTPException:
    return HTTPException(
        503,
        detail={"code": "CATEGORY_CONFIGURATION_INVALID", "message": "市场分类配置暂不可用。"},
    )


router = APIRouter(prefix="/market-categories", tags=["market"])


@router.get("", response_model=MarketCategoryList)
def market_categories(response: Response) -> MarketCategoryList:
    response.headers["Cache-Control"] = "no-store"
    try:
        return MarketCategoryList(items=visible_categories())
    except CategoryConfigurationUnavailable:
        raise category_error() from None
