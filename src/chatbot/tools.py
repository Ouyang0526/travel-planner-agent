"""Typed read-only REST tools used by the travel agent."""

from __future__ import annotations

import logging
import os
from datetime import date as calendar_date
from datetime import datetime, timedelta, timezone
from time import perf_counter
from urllib.parse import urlparse

import httpx
from langchain_core.tools import tool

from travel_domain.models import (
    GuideSearchResult,
    GuideSource,
    ToolMeta,
    TrainOption,
    TrainSearchResult,
    TrainSeat,
)

logger = logging.getLogger("travel_agent.chatbot.tools")

TAVILY_SEARCH_URL = "https://api.tavily.com/search"
JUHE_TRAIN_URL = "https://apis.juhe.cn/fapigw/train/query"
SHANGHAI_TZ = timezone(timedelta(hours=8))
TRAVEL_GUIDE_DOMAINS = ("xiaohongshu.com", "dianping.com")


def _required_key(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"缺少环境变量 {name}")
    return value


def _now() -> datetime:
    return datetime.now(SHANGHAI_TZ)


def _is_travel_guide_url(url: str) -> bool:
    hostname = urlparse(url).hostname or ""
    return any(
        hostname == domain or hostname.endswith(f".{domain}")
        for domain in TRAVEL_GUIDE_DOMAINS
    )


async def search_travel_guides_result(
    destination: str, interests: str = ""
) -> GuideSearchResult:
    """Return typed public Xiaohongshu and Dianping guide snippets."""
    destination = destination.strip()
    if not destination:
        raise ValueError("destination 不能为空")
    started = perf_counter()
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                TAVILY_SEARCH_URL,
                headers={"Authorization": f"Bearer {_required_key('TAVILY_API_KEY')}"},
                json={
                    "query": f"{destination} {interests.strip()} 旅行攻略".strip(),
                    "search_depth": "basic",
                    "topic": "general",
                    "max_results": 5,
                    "include_domains": list(TRAVEL_GUIDE_DOMAINS),
                    "include_answer": False,
                    "include_raw_content": False,
                },
            )
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:
        logger.error("Tavily guide search failed: %s", type(exc).__name__)
        raise

    results = payload.get("results")
    if not isinstance(results, list):
        raise RuntimeError("Tavily 响应缺少 results")
    sources = [
        GuideSource(
            source_id=f"guide:{index}",
            title=item["title"],
            summary=item["content"],
            url=item["url"],
            score=item.get("score"),
        )
        for index, item in enumerate(results[:5], start=1)
        if _is_travel_guide_url(item["url"])
    ]
    return GuideSearchResult(
        query=payload.get("query")
        or f"{destination} {interests.strip()} 旅行攻略".strip(),
        sources=sources,
        meta=ToolMeta(
            provider="tavily",
            source=TAVILY_SEARCH_URL,
            queried_at=_now(),
            latency_ms=round((perf_counter() - started) * 1000),
        ),
    )


@tool
async def search_travel_guides(destination: str, interests: str = "") -> dict:
    """Search public Xiaohongshu and Dianping travel-guide snippets."""
    result = await search_travel_guides_result(destination, interests)
    return result.model_dump(mode="json")


async def query_train_schedule_result(
    departure: str, arrival: str, travel_date: calendar_date
) -> TrainSearchResult:
    """Return typed train schedules for a route within the next 15 days."""
    departure = departure.strip()
    arrival = arrival.strip()
    if not departure or not arrival:
        raise ValueError("departure 和 arrival 不能为空")
    days_ahead = (travel_date - _now().date()).days
    if not 0 <= days_ahead <= 15:
        raise ValueError("日期必须在今天至未来 15 天内")

    started = perf_counter()
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                JUHE_TRAIN_URL,
                data={
                    "key": _required_key("JUHE_API_KEY"),
                    "search_type": "1",
                    "departure_station": departure,
                    "arrival_station": arrival,
                    "date": travel_date.isoformat(),
                    "enable_booking": "2",
                },
            )
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:
        logger.error("Juhe train request failed: %s", type(exc).__name__)
        raise

    error_code = payload.get("error_code")
    if error_code != 0:
        logger.error("Juhe train API returned an error: code=%s", error_code)
        raise RuntimeError(
            f"聚合数据错误 {error_code}: {payload.get('reason', '未知错误')}"
        )
    results = payload.get("result")
    if not isinstance(results, list):
        raise RuntimeError("聚合数据响应缺少 result")

    trains = []
    for index, train in enumerate(results[:10], start=1):
        seats = [
            TrainSeat(
                seat_name=price["seat_name"],
                price=price.get("price"),
                availability=price.get("num"),
            )
            for price in train.get("prices", [])
        ]
        trains.append(
            TrainOption(
                train_no=train["train_no"],
                departure_station=train["departure_station"],
                arrival_station=train["arrival_station"],
                departure_time=train["departure_time"],
                arrival_time=train["arrival_time"],
                duration=train["duration"],
                seats=seats,
                source_id=f"train:{index}",
            )
        )
    return TrainSearchResult(
        departure=departure,
        arrival=arrival,
        travel_date=travel_date,
        trains=trains,
        notice="车次及余票请以铁路12306实时查询为准",
        meta=ToolMeta(
            provider="juhe",
            source=JUHE_TRAIN_URL,
            queried_at=_now(),
            latency_ms=round((perf_counter() - started) * 1000),
        ),
    )


@tool
async def query_train_schedule(
    departure: str, arrival: str, date: str
) -> dict:
    """Query read-only train schedules for a route within the next 15 days."""
    result = await query_train_schedule_result(
        departure, arrival, calendar_date.fromisoformat(date)
    )
    return result.model_dump(mode="json")


TOOLS = [search_travel_guides, query_train_schedule]
