"""High-level typed gateway for the official Amap MCP server."""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from time import perf_counter
from typing import Any

from langchain_mcp_adapters.client import MultiServerMCPClient

from chatbot.tools import SHANGHAI_TZ
from travel_domain.models import (
    GeoPoint,
    HotelSearchResult,
    PoiOption,
    PoiSearchResult,
    RouteResult,
    ToolMeta,
    WeatherDay,
    WeatherResult,
)

logger = logging.getLogger("travel_agent.chatbot.amap_mcp")

AMAP_MCP_URL = "https://mcp.amap.com/mcp?key={key}"
TOOL_FIELDS = {
    "maps_text_search": {"keywords", "city"},
    "maps_search_detail": {"id"},
    "maps_weather": {"city"},
    "maps_direction_walking": {"origin", "destination"},
    "maps_direction_transit_integrated": {
        "origin",
        "destination",
        "city",
        "cityd",
    },
}


def _required_key() -> str:
    value = os.environ.get("AMAP_MCP_KEY")
    if not value:
        raise RuntimeError("缺少环境变量 AMAP_MCP_KEY")
    return value


def _location(value: str) -> GeoPoint:
    longitude, latitude = value.split(",", maxsplit=1)
    return GeoPoint(longitude=float(longitude), latitude=float(latitude))


def _json_payload(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        decoded = json.loads(value)
        if not isinstance(decoded, dict):
            raise ValueError("高德 MCP 返回值必须是 JSON 对象")
        return decoded
    if isinstance(value, list):
        return _json_payload(_content_text(value))
    content = getattr(value, "content", None)
    if isinstance(content, str):
        return _json_payload(content)
    if isinstance(content, list):
        return _json_payload(_content_text(content))
    raise ValueError("无法解析高德 MCP 返回值")


def _content_text(blocks: list[Any]) -> str:
    """Join MCP text content blocks into one string."""
    return "".join(
        part.get("text", "") if isinstance(part, dict) else getattr(part, "text", "")
        for part in blocks
    )


def _items(payload: dict[str, Any], name: str) -> list[dict[str, Any]]:
    value = payload.get(name)
    if value is None and isinstance(payload.get("data"), dict):
        value = payload["data"].get(name)
    if not isinstance(value, list):
        raise ValueError(f"高德 MCP 响应缺少 {name}")
    return value


def _rating(item: dict[str, Any]) -> float | None:
    """Read a rating from the real MCP shape or the legacy Web-API shape."""
    raw = item.get("rating")
    if raw is None:
        raw = (item.get("biz_ext") or {}).get("rating")
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _poi(item: dict[str, Any]) -> PoiOption:
    """Build a PoiOption from either the real MCP or legacy field layout."""
    location = None
    if item.get("location"):
        location = _location(item["location"])
    return PoiOption(
        poi_id=item["id"],
        name=item["name"],
        address=item.get("address", ""),
        location=location,
        category=item.get("type") or item.get("typecode"),
        rating=_rating(item),
        source_id=f"amap-poi:{item['id']}",
    )


class AmapMCPGateway:
    """Expose a stable project contract over the Amap MCP tool schemas."""

    def __init__(self) -> None:
        """Create an uninitialized application-scoped gateway."""
        self._client: MultiServerMCPClient | None = None
        self._tools: dict[str, Any] | None = None

    async def initialize(self) -> None:
        """Discover the whitelist and verify each input schema."""
        key = _required_key()
        self._client = MultiServerMCPClient(
            {
                "amap": {
                    "transport": "streamable_http",
                    "url": AMAP_MCP_URL.format(key=key),
                }
            }
        )
        try:
            discovered = {tool.name: tool for tool in await self._client.get_tools()}
            self.validate_tools(discovered)
        except Exception as exc:
            logger.error("Amap MCP initialization failed: %s", type(exc).__name__)
            raise
        self._tools = {name: discovered[name] for name in TOOL_FIELDS}

    @staticmethod
    def validate_tools(discovered: dict[str, Any]) -> None:
        """Validate the discovered whitelist and its required input fields.

        Accepts both pydantic args_schema (older adapters) and plain JSON-schema
        dicts (langchain-mcp-adapters >= 0.3 StructuredTool conversion).
        """
        missing = set(TOOL_FIELDS) - set(discovered)
        if missing:
            raise RuntimeError(f"高德 MCP 缺少工具：{', '.join(sorted(missing))}")
        for name, required_fields in TOOL_FIELDS.items():
            schema = discovered[name].args_schema
            if hasattr(schema, "model_json_schema"):
                schema = schema.model_json_schema()
            properties = set(schema.get("properties", {}))
            absent = required_fields - properties
            if absent:
                raise RuntimeError(
                    f"高德 MCP 工具 {name} 缺少参数：{', '.join(sorted(absent))}"
                )

    async def _call(self, name: str, arguments: dict[str, Any]) -> tuple[dict, ToolMeta]:
        started = perf_counter()
        try:
            if self._tools is None:
                await self.initialize()
            result = await self._tools[name].ainvoke(arguments)
            payload = _json_payload(result)
        except Exception as exc:
            logger.error(
                "Amap MCP call failed: tool=%s reason=%s",
                name,
                type(exc).__name__,
            )
            raise
        return payload, ToolMeta(
            provider="amap_mcp",
            source=name,
            queried_at=datetime.now(SHANGHAI_TZ),
            latency_ms=round((perf_counter() - started) * 1000),
        )

    async def search_pois(
        self, city: str, keywords: str, *, hotels: bool = False
    ) -> PoiSearchResult | HotelSearchResult:
        """Search typed attraction or hotel candidates."""
        payload, meta = await self._call(
            "maps_text_search", {"keywords": keywords, "city": city}
        )
        pois = [_poi(item) for item in _items(payload, "pois")]
        if hotels:
            return HotelSearchResult(query=keywords, city=city, hotels=pois, meta=meta)
        return PoiSearchResult(query=keywords, city=city, pois=pois, meta=meta)

    async def get_poi_detail(self, poi_id: str) -> PoiOption:
        """Fetch authoritative details for one selected POI."""
        payload, _ = await self._call("maps_search_detail", {"id": poi_id})
        items = payload.get("pois")
        if isinstance(items, list) and items and "name" in items[0]:
            item = items[0]
        else:
            # Real MCP shape: the detail is a flat POI object without a "pois" key.
            item = payload
        return _poi(item)

    async def query_weather(self, city: str) -> WeatherResult:
        """Return typed destination weather forecasts."""
        payload, meta = await self._call("maps_weather", {"city": city})
        forecasts = _items(payload, "forecasts")
        first = forecasts[0] if forecasts else {}
        # Real MCP returns a flat list of day objects; legacy shape nests them
        # under the first forecast's "casts" key.
        casts = (
            first.get("casts")
            if isinstance(first.get("casts"), list)
            else forecasts
        )
        return WeatherResult(
            city=city,
            forecasts=[
                WeatherDay(
                    weather_date=date.fromisoformat(item["date"]),
                    day_weather=item["dayweather"],
                    night_weather=item["nightweather"],
                    min_temperature=item.get("nighttemp"),
                    max_temperature=item.get("daytemp"),
                    source_id=f"amap-weather:{city}:{item['date']}",
                )
                for item in casts
            ],
            meta=meta,
        )

    async def query_route(
        self,
        origin: PoiOption,
        destination: PoiOption,
        *,
        city: str,
        mode: str,
    ) -> RouteResult:
        """Query a walking or integrated-transit route between two POIs."""
        tool_name = (
            "maps_direction_transit_integrated"
            if mode == "transit"
            else "maps_direction_walking"
        )
        arguments = {
            "origin": f"{origin.location.longitude},{origin.location.latitude}",
            "destination": (
                f"{destination.location.longitude},{destination.location.latitude}"
            ),
        }
        if mode == "transit":
            arguments.update({"city": city, "cityd": city})
        payload, meta = await self._call(tool_name, arguments)
        route = payload.get("route", payload.get("data", payload))
        paths = route.get("paths") or route.get("transits")
        if not isinstance(paths, list) or not paths:
            raise ValueError("高德 MCP 路线响应缺少 paths/transits")
        first = paths[0]
        steps = first.get("steps", first.get("segments", []))
        instructions: list[str] = []
        polylines: list[str] = []

        def collect(value: Any) -> None:
            if isinstance(value, list):
                for item in value:
                    collect(item)
            elif isinstance(value, dict):
                instruction = value.get("instruction") or value.get("name")
                if instruction:
                    instructions.append(str(instruction))
                if value.get("polyline"):
                    polylines.extend(str(value["polyline"]).split(";"))
                for nested in value.values():
                    if isinstance(nested, (dict, list)):
                        collect(nested)

        collect(steps)
        # Real transit responses put distance on the top-level payload instead
        # of the first transit; durations arrive as numeric strings.
        distance = first.get("distance")
        if distance is None:
            distance = payload.get("distance") or route.get("distance") or 0
        duration = first.get("duration")
        if duration is None:
            duration = payload.get("duration") or 0
        return RouteResult(
            origin_poi_id=origin.poi_id,
            destination_poi_id=destination.poi_id,
            mode=mode,
            distance_meters=int(distance),
            duration_seconds=int(duration),
            steps=instructions,
            polyline=[_location(point) for point in polylines],
            source_id=f"amap-route:{origin.poi_id}:{destination.poi_id}",
            meta=meta,
        )


amap_gateway = AmapMCPGateway()
