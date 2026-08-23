"""Build, validate, and render structured travel plans."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from travel_domain.models import (
    Activity,
    BudgetBreakdown,
    BudgetItem,
    DayPlan,
    GuideSearchResult,
    HotelSearchResult,
    PlanValidationError,
    PlanWarning,
    PoiOption,
    PoiSearchResult,
    RouteLeg,
    RouteResult,
    SourceRef,
    TrainSearchResult,
    TripPlan,
    TripPlanDraft,
    TripPlanRequest,
    WeatherResult,
)

SHANGHAI_TZ = timezone(timedelta(hours=8))


def _source(source_id: str, provider: str, title: str, queried_at, url=None) -> SourceRef:
    return SourceRef(
        source_id=source_id,
        provider=provider,
        title=title,
        url=url,
        queried_at=queried_at,
    )


def build_trip_plan(
    request: TripPlanRequest,
    draft: TripPlanDraft,
    guides: GuideSearchResult,
    trains: TrainSearchResult,
    pois: PoiSearchResult,
    hotels: HotelSearchResult,
    weather: WeatherResult,
    detailed_pois: list[PoiOption],
    routes: list[RouteResult],
) -> TripPlan:
    """Merge a model draft with authoritative tool fields."""
    poi_by_id = {poi.poi_id: poi for poi in [*pois.pois, *detailed_pois]}
    hotel_by_id = {hotel.poi_id: hotel for hotel in hotels.hotels}
    train_by_no = {train.train_no: train for train in trains.trains}
    route_by_pair = {
        (route.origin_poi_id, route.destination_poi_id): route for route in routes
    }
    selected_train = (
        train_by_no.get(draft.selected_train_no)
        if draft.selected_train_no
        else None
    )
    selected_hotel = hotel_by_id[draft.selected_hotel_id]

    days = []
    for draft_day in draft.days:
        activities = [
            Activity(
                poi_id=item.poi_id,
                name=poi_by_id[item.poi_id].name,
                address=poi_by_id[item.poi_id].address,
                location=poi_by_id[item.poi_id].location,
                category=poi_by_id[item.poi_id].category,
                start_time=item.start_time,
                end_time=item.end_time,
                notes=item.notes,
                source_id=poi_by_id[item.poi_id].source_id,
            )
            for item in draft_day.activities
        ]
        route_legs = []
        for origin, destination in zip(activities, activities[1:], strict=False):
            route = route_by_pair[(origin.poi_id, destination.poi_id)]
            route_legs.append(
                RouteLeg(
                    origin_poi_id=route.origin_poi_id,
                    destination_poi_id=route.destination_poi_id,
                    mode=route.mode,
                    distance_meters=route.distance_meters,
                    duration_seconds=route.duration_seconds,
                    steps=route.steps,
                    polyline=route.polyline,
                    source_id=route.source_id,
                )
            )
        day_weather = next(
            (item for item in weather.forecasts if item.weather_date == draft_day.plan_date),
            None,
        )
        days.append(
            DayPlan(
                plan_date=draft_day.plan_date,
                activities=activities,
                routes=route_legs,
                weather=day_weather,
                hotel=selected_hotel,
            )
        )

    budget_items = [item for item in draft.budget_items if item.category != "train"]
    train_prices = (
        [seat.price for seat in selected_train.seats if seat.price is not None]
        if selected_train
        else []
    )
    if selected_train and train_prices:
        budget_items.append(
            BudgetItem(
                category="train",
                amount=min(train_prices),
                estimated=False,
                description=f"{selected_train.train_no} 单程车票",
            )
        )
    elif selected_train:
        draft_train = next(
            (item for item in draft.budget_items if item.category == "train"), None
        )
        if draft_train:
            budget_items.append(draft_train)

    sources = [
        _source(item.source_id, "tavily", item.title, guides.meta.queried_at, item.url)
        for item in guides.sources
    ]
    if selected_train:
        sources.append(
            _source(
                selected_train.source_id,
                "juhe",
                f"{selected_train.train_no} {trains.departure}至{trains.arrival}",
                trains.meta.queried_at,
            )
        )
    used_pois = {
        activity.poi_id: poi_by_id[activity.poi_id]
        for day in days
        for activity in day.activities
    }
    used_pois[selected_hotel.poi_id] = selected_hotel
    sources.extend(
        _source(
            item.source_id,
            "amap_mcp",
            item.name,
            hotels.meta.queried_at if item.poi_id == selected_hotel.poi_id else pois.meta.queried_at,
        )
        for item in used_pois.values()
    )
    sources.extend(
        _source(
            item.source_id,
            "amap_mcp",
            f"{weather.city} {item.weather_date.isoformat()} 天气",
            weather.meta.queried_at,
        )
        for item in weather.forecasts
        if request.start_date
        <= item.weather_date
        <= request.start_date + timedelta(days=request.days - 1)
    )
    sources.extend(
        _source(
            route.source_id,
            "amap_mcp",
            f"{route.origin_poi_id} 至 {route.destination_poi_id} 路线",
            route.meta.queried_at,
        )
        for route in routes
    )
    unique_sources = {item.source_id: item for item in sources}

    return TripPlan(
        destination=request.destination,
        start_date=request.start_date,
        end_date=request.start_date + timedelta(days=request.days - 1),
        days=days,
        intercity_transport=[selected_train] if selected_train else [],
        budget=BudgetBreakdown(
            items=budget_items,
            total=round(sum(item.amount for item in budget_items), 2),
            limit=request.budget,
        ),
        preferences_used=draft.preferences_used,
        sources=list(unique_sources.values()),
        generated_at=datetime.now(SHANGHAI_TZ),
    )


def validate_trip_plan(plan: TripPlan) -> list[str]:
    """Return deterministic route, time, budget, date, and provenance violations."""
    violations: list[str] = []
    if not plan.days:
        return ["行程天数为空"]
    expected_dates = [
        plan.start_date + timedelta(days=index) for index in range(len(plan.days))
    ]
    if [day.plan_date for day in plan.days] != expected_dates:
        violations.append("行程日期不连续")
    if plan.end_date != expected_dates[-1]:
        violations.append("结束日期与行程天数不一致")

    source_ids = {source.source_id for source in plan.sources}
    for day in plan.days:
        for current, following in zip(day.activities, day.activities[1:], strict=False):
            if current.end_time > following.start_time:
                violations.append(f"{day.plan_date} 活动时间重叠")
        expected_pairs = [
            (left.poi_id, right.poi_id)
            for left, right in zip(day.activities, day.activities[1:], strict=False)
        ]
        actual_pairs = [
            (route.origin_poi_id, route.destination_poi_id) for route in day.routes
        ]
        if actual_pairs != expected_pairs:
            violations.append(f"{day.plan_date} 相邻活动路线不完整或端点不一致")
        for index, route in enumerate(day.routes):
            available = datetime.combine(
                day.plan_date, day.activities[index + 1].start_time
            ) - datetime.combine(day.plan_date, day.activities[index].end_time)
            if route.duration_seconds > available.total_seconds():
                violations.append(f"{day.plan_date} 第{index + 1}段换乘时间不足")
        for activity in day.activities:
            if activity.source_id not in source_ids:
                violations.append(f"活动 {activity.name} 缺少来源关联")
        if day.hotel and day.hotel.source_id not in source_ids:
            violations.append(f"酒店 {day.hotel.name} 缺少来源关联")
        if day.weather and day.weather.source_id not in source_ids:
            violations.append(f"{day.plan_date} 天气缺少来源关联")
        for route in day.routes:
            if route.source_id not in source_ids:
                violations.append(
                    f"路线 {route.origin_poi_id}->{route.destination_poi_id} 缺少来源关联"
                )

    item_total = round(sum(item.amount for item in plan.budget.items), 2)
    if item_total != round(plan.budget.total, 2):
        violations.append("预算分项之和与总额不一致")
    if plan.budget.limit is not None and plan.budget.total > plan.budget.limit:
        violations.append("预算总额超过用户上限")
    for train in plan.intercity_transport:
        if train.source_id not in source_ids:
            violations.append(f"车次 {train.train_no} 缺少来源关联")
    return violations


def require_valid_plan(plan: TripPlan) -> None:
    """Raise the public planning error when deterministic validation fails."""
    violations = validate_trip_plan(plan)
    if violations:
        raise PlanValidationError(violations)


def merge_plan_warnings(plan: TripPlan, warnings: list[PlanWarning]) -> TripPlan:
    """Return a copy of the plan with reviewer warnings merged and deduplicated."""
    merged = list(plan.warnings)
    seen = {(item.code, item.related_day) for item in merged}
    for item in warnings:
        key = (item.code, item.related_day)
        if key not in seen:
            merged.append(item)
            seen.add(key)
    return plan.model_copy(update={"warnings": merged})


def render_trip_plan_markdown(plan: TripPlan) -> str:
    """Render a validated TripPlan without reparsing model text."""
    lines = [
        f"# {plan.destination}{len(plan.days)}日旅行计划",
        "",
        f"- 日期：{plan.start_date} 至 {plan.end_date}",
        f"- 预算：¥{plan.budget.total:.2f}",
        f"- 使用偏好：{'、'.join(plan.preferences_used) or '无'}",
        "",
        "## 推荐车次",
    ]
    for train in plan.intercity_transport:
        lines.append(
            f"- {train.train_no}：{train.departure_time} {train.departure_station} → "
            f"{train.arrival_time} {train.arrival_station}，历时 {train.duration}"
        )
    lines.extend(["", "## 每日行程"])
    for day in plan.days:
        lines.extend(["", f"### {day.plan_date}"])
        if day.weather:
            lines.append(
                f"天气：{day.weather.day_weather}/{day.weather.night_weather}，"
                f"{day.weather.min_temperature}~{day.weather.max_temperature}℃"
            )
        for activity in day.activities:
            lines.append(
                f"- {activity.start_time.strftime('%H:%M')}–"
                f"{activity.end_time.strftime('%H:%M')} {activity.name}（{activity.address}）"
            )
        if day.hotel:
            lines.append(f"- 住宿：{day.hotel.name}（{day.hotel.address}）")
    lines.extend(["", "## 预算"])
    for item in plan.budget.items:
        marker = "（估算）" if item.estimated else ""
        lines.append(f"- {item.description}：¥{item.amount:.2f}{marker}")
    if plan.warnings:
        lines.extend(["", "## 规划提示"])
        for warning in plan.warnings:
            suffix = f"（{warning.related_day}）" if warning.related_day else ""
            lines.append(f"- {warning.message}{suffix}")
    lines.extend(["", "## 来源"])
    for source in plan.sources:
        title = f"[{source.title}]({source.url})" if source.url else source.title
        lines.append(
            f"- {title}｜{source.provider}｜查询时间 "
            f"{source.queried_at.isoformat(timespec='seconds')}"
        )
    lines.extend(["", "车次及余票请以铁路12306实时查询为准。"])
    return "\n".join(lines)
