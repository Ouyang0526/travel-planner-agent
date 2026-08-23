"""Flet controls and Amap HTML derived directly from TripPlan.

The AI reply renders a single compact itinerary overview (transport, costs and
day-by-day timeline in chronological order) followed by the full Markdown as
supplementary text. The map opens in a new browser tab on web/desktop (served
by :mod:`travel_app.map_server`) or in a :class:`flet_webview.WebView` on
Android/iOS/macOS (its ``load_html`` method is unsupported on web).
"""

from __future__ import annotations

import json
from typing import Any, Callable

import flet as ft

from travel_domain.models import TripPlan

INK = "#17324D"
MUTED = "#667085"
SURFACE = "#FFFFFF"
BORDER = "#E4E7EC"
PRIMARY = "#D9634F"


def _card(title: str, controls: list[ft.Control]) -> ft.Container:
    return ft.Container(
        content=ft.Column(
            [
                ft.Text(
                    title,
                    size=17,
                    weight=ft.FontWeight.W_600,
                    color=INK,
                    selectable=True,
                ),
                *controls,
            ],
            spacing=10,
        ),
        padding=16,
        bgcolor=SURFACE,
        border=ft.Border.all(1, BORDER),
        border_radius=16,
    )


def build_map_html(plan: TripPlan, js_key: str, security_code: str) -> str:
    """Create an Amap JS API document with an annotated legend."""
    points = [
        {
            "day": day.plan_date.isoformat(),
            "index": index,
            "name": activity.name,
            "lng": activity.location.longitude,
            "lat": activity.location.latitude,
        }
        for day in plan.days
        for index, activity in enumerate(day.activities, start=1)
    ]
    lines = [
        [[point.longitude, point.latitude] for point in route.polyline]
        for day in plan.days
        for route in day.routes
        if route.polyline
    ]
    legend_items = "".join(
        f'<div><span class="lg-num">{point["index"]}</span>{point["name"]}</div>'
        for point in points
    )
    center = [points[0]["lng"], points[0]["lat"]]
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
html,body,#map{{width:100%;height:100%;margin:0}}
.marker{{background:#D9634F;color:white;padding:5px 8px;border-radius:14px;
  font:12px 'Segoe UI',sans-serif;white-space:nowrap}}
#legend{{position:absolute;top:12px;right:12px;background:rgba(255,255,255,.95);
  border-radius:10px;padding:10px 14px;font:12px 'Segoe UI',sans-serif;
  box-shadow:0 2px 10px rgba(0,0,0,.18);z-index:1000;max-height:75%;
  overflow:auto;line-height:1.8;min-width:150px}}
#legend b{{font-size:13px}}
.lg-dot{{display:inline-block;width:10px;height:10px;border-radius:50%;
  background:#D9634F;margin-right:6px}}
.lg-line{{display:inline-block;width:22px;height:4px;border-radius:2px;
  background:#2E7D6B;margin-right:6px;vertical-align:middle}}
.lg-num{{display:inline-block;width:18px;height:18px;line-height:18px;
  text-align:center;border-radius:50%;background:#D9634F;color:white;
  font-size:11px;margin-right:6px}}
#legend hr{{border:none;border-top:1px solid #eee;margin:6px 0}}
</style>
<script>window._AMapSecurityConfig={{securityJsCode:{json.dumps(security_code)}}};</script>
<script src="https://webapi.amap.com/maps?v=2.0&key={js_key}"></script></head>
<body><div id="map"></div>
<div id="legend">
  <b>图注</b>
  <div><span class="lg-dot"></span>景点标记（数字为当日顺序）</div>
  <div><span class="lg-line"></span>市内路线（地铁/步行）</div>
  <hr>
  {legend_items}
</div>
<script>
const points={json.dumps(points, ensure_ascii=False)};
const lines={json.dumps(lines, ensure_ascii=False)};
const map=new AMap.Map('map',{{zoom:12,center:{json.dumps(center)}}});
points.forEach(p=>new AMap.Marker({{position:[p.lng,p.lat],
  content:`<div class="marker">${{p.index}} ${{p.name}}</div>`,
  offset:new AMap.Pixel(-12,-15)}}).setMap(map));
lines.forEach(path=>new AMap.Polyline({{path,strokeColor:'#2E7D6B',
  strokeWeight:6,strokeOpacity:0.85}}).setMap(map));
map.setFitView();
</script></body></html>"""


def _warnings_card(plan: TripPlan) -> ft.Container | None:
    """Render reviewer warnings as a soft amber notice, or nothing when absent."""
    if not plan.warnings:
        return None
    rows: list[ft.Control] = []
    for warning in plan.warnings:
        suffix = f"（{warning.related_day}）" if warning.related_day else ""
        rows.append(
            ft.Text(
                f"{warning.message}{suffix}",
                color="#9A6700",
                size=13,
                selectable=True,
            )
        )
    return ft.Container(
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(ft.Icons.INFO_OUTLINE, color="#9A6700", size=18),
                        ft.Text(
                            "规划提示",
                            size=13,
                            weight=ft.FontWeight.W_600,
                            color="#9A6700",
                        ),
                    ],
                    spacing=6,
                ),
                *rows,
            ],
            spacing=6,
        ),
        padding=12,
        bgcolor="#FFF7E6",
        border=ft.Border.all(1, "#F2DCA8"),
        border_radius=12,
        margin=ft.Margin.only(bottom=12),
    )


def _mode_label(mode: str) -> str:
    return "步行" if mode == "walk" else "地铁/公交"


def _build_overview(plan: TripPlan) -> ft.Container:
    """One compact overview card: transport, costs, and the chronological plan."""
    header: list[ft.Control] = [
        ft.Row(
            [
                ft.Text(
                    f"{plan.destination}{len(plan.days)}日旅行计划",
                    size=18,
                    weight=ft.FontWeight.BOLD,
                    color=INK,
                    selectable=True,
                ),
                ft.Text(
                    f"¥{plan.budget.total:.2f}",
                    color=PRIMARY,
                    weight=ft.FontWeight.BOLD,
                    selectable=True,
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        ),
        ft.Text(
            f"{plan.start_date} 至 {plan.end_date} ｜ "
            f"偏好：{'、'.join(plan.preferences_used) or '无'}",
            color=MUTED,
            selectable=True,
        ),
    ]

    transport_rows: list[ft.Control] = []
    for train in plan.intercity_transport:
        transport_rows.append(
            ft.Text(
                f"🚄 {train.train_no}：{train.departure_time} {train.departure_station} → "
                f"{train.arrival_time} {train.arrival_station}｜历时 {train.duration}",
                size=13,
                selectable=True,
            )
        )

    day_rows: list[ft.Control] = []
    for day_index, day in enumerate(plan.days, start=1):
        weather = ""
        if day.weather:
            weather = (
                f"　天气：{day.weather.day_weather}/{day.weather.night_weather} "
                f"{day.weather.min_temperature}~{day.weather.max_temperature}℃"
            )
        day_rows.append(
            ft.Text(
                f"第{day_index}天 {day.plan_date}{weather}",
                weight=ft.FontWeight.W_600,
                color=INK,
                selectable=True,
            )
        )
        for activity_index, activity in enumerate(day.activities):
            day_rows.append(
                ft.Text(
                    f"  {activity.start_time.strftime('%H:%M')}–"
                    f"{activity.end_time.strftime('%H:%M')}  {activity.name}"
                    f"（{activity.address}）",
                    size=13,
                    selectable=True,
                )
            )
            if activity_index < len(day.routes):
                route = day.routes[activity_index]
                day_rows.append(
                    ft.Text(
                        f"    ↳ {_mode_label(route.mode)} "
                        f"{route.distance_meters / 1000:.1f}km · 约{round(route.duration_seconds / 60)}分钟",
                        color=MUTED,
                        size=12,
                        selectable=True,
                    )
                )
        if day.hotel:
            day_rows.append(
                ft.Text(
                    f"  住宿：{day.hotel.name}",
                    color=MUTED,
                    size=13,
                    selectable=True,
                )
            )

    budget_rows: list[ft.Control] = [
        ft.Row(
            [
                ft.Text(item.description, expand=True, size=13, selectable=True),
                ft.Text(
                    f"¥{item.amount:.2f}{'（估算）' if item.estimated else ''}",
                    color=PRIMARY,
                    size=13,
                    selectable=True,
                ),
            ]
        )
        for item in plan.budget.items
    ] + [
        ft.Divider(),
        ft.Row(
            [
                ft.Text("合计", weight=ft.FontWeight.BOLD, color=INK, selectable=True),
                ft.Text(
                    f"¥{plan.budget.total:.2f}",
                    weight=ft.FontWeight.BOLD,
                    color=PRIMARY,
                    selectable=True,
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        ),
    ]

    sections: list[ft.Control] = []
    if transport_rows:
        sections.append(
            ft.Column([ft.Divider(), *transport_rows], spacing=6)
        )
    sections.append(ft.Column([ft.Divider(), *day_rows], spacing=6))
    sections.append(ft.Column([ft.Divider(), *budget_rows], spacing=6))
    return _card("行程概览", [*header, *sections])


def build_trip_plan_view(
    plan: TripPlan,
    js_key: str,
    security_code: str,
    *,
    markdown: str = "",
    on_tap_link=None,
    map_url: str | None = None,
    on_open_map: Callable[[Any], Any] | None = None,
) -> tuple[ft.Control, Any, str]:
    """Build the overview card, map action, and supplementary Markdown.

    Returns ``(control, map_view, map_html)`` where ``map_view`` is a
    :class:`flet_webview.WebView` on mobile/macOS (call ``load_html`` on it)
    and ``None`` on web/desktop, where an "open map" button is shown instead.
    """
    overview = _build_overview(plan)
    warning_card = _warnings_card(plan)

    map_view: Any = None
    if map_url is None:
        # Mobile/macOS only: the WebView load_html method is unsupported on web.
        import flet_webview as fwv  # noqa: PLC0415

        map_view = fwv.WebView(url="about:blank", expand=True)
        map_panel = ft.Container(
            map_view,
            height=420,
            border_radius=16,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        )
    else:
        map_panel = ft.Container(
            ft.FilledButton(
                content="打开高德地图",
                icon=ft.Icons.MAP_OUTLINED,
                on_click=on_open_map,
                height=44,
            ),
            alignment=ft.Alignment.CENTER,
            padding=16,
        )

    supplement = ft.Container(
        ft.Column(
            [
                ft.Text(
                    "规划说明",
                    size=15,
                    weight=ft.FontWeight.W_600,
                    color=INK,
                    selectable=True,
                ),
                ft.Markdown(
                    markdown,
                    selectable=True,
                    extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                    on_tap_link=on_tap_link,
                ),
            ],
            spacing=8,
        ),
        padding=16,
        bgcolor=SURFACE,
        border=ft.Border.all(1, BORDER),
        border_radius=16,
    )

    controls: list[ft.Control] = [
        overview,
        *([warning_card] if warning_card else []),
        map_panel,
        supplement,
    ]
    return (
        ft.Column(controls, spacing=12),
        map_view,
        build_map_html(plan, js_key, security_code),
    )
