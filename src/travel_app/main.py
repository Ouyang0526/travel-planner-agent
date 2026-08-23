"""Flet desktop interface for personalized travel planning."""

import asyncio
import calendar
import os
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

import flet as ft
from dotenv import load_dotenv

from travel_app.client import run_chat
from travel_app.map_server import publish as publish_map
from travel_app.model import (
    ConversationState,
    TripForm,
    build_trip_request,
    summarize_trip_request,
)
from travel_app.plan_view import build_map_html, build_trip_plan_view
from travel_domain.models import MessageResult, TripPlanRequest, TripPlanResult

load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=True)


def is_safe_source_url(url: str) -> bool:
    """Return whether a source URL can be delegated to the browser."""
    return urlparse(url).scheme in {"http", "https"}

BACKGROUND = "#F6F1E8"
SURFACE = "#FFFCF7"
SURFACE_MUTED = "#F3ECE1"
FIELD_BACKGROUND = "#FBF7F0"
INK = "#172B48"
MUTED = "#66717D"
PRIMARY = "#D9634F"
PRIMARY_DARK = "#B94A3A"
SAGE = "#64796B"
BORDER = "#DED5C7"
ERROR = "#B42318"
ERROR_BACKGROUND = "#FDECEA"
WHITE = "#FFFFFF"


def create_form_fields() -> dict[str, ft.TextField]:
    """Create the reusable controls for the trip form."""
    fields = {
        "destination": ft.TextField(label="目的地 *", hint_text="例如：苏州"),
        "departure": ft.TextField(label="出发站 *", hint_text="例如：北京南"),
        "arrival": ft.TextField(label="到达站 *", hint_text="例如：苏州北"),
        "travel_date": ft.TextField(
            label="出发日期 *", hint_text="YYYY-MM-DD"
        ),
        "days": ft.TextField(
            label="旅行天数 *", value="3", keyboard_type=ft.KeyboardType.NUMBER
        ),
        "budget": ft.TextField(label="预算", hint_text="例如：2500 元"),
        "pace": ft.TextField(label="旅行节奏", hint_text="例如：慢节奏"),
        "interests": ft.TextField(
            label="兴趣偏好", hint_text="园林、美食、摄影", multiline=True
        ),
        "transport": ft.TextField(label="交通偏好", hint_text="高铁、少步行"),
        "accommodation": ft.TextField(label="住宿偏好", hint_text="近地铁、安静"),
        "food": ft.TextField(label="饮食偏好", hint_text="本帮菜、不吃辣"),
        "avoidances": ft.TextField(
            label="避雷项", hint_text="不去排队过久的景点", multiline=True
        ),
    }
    for field in fields.values():
        field.filled = True
        field.bgcolor = FIELD_BACKGROUND
        field.border_color = BORDER
        field.focused_border_color = PRIMARY
        field.border_radius = 12
        field.cursor_color = PRIMARY
        field.text_size = 14
        field.label_style = ft.TextStyle(color=MUTED, size=13)
    return fields


def build_form_panel(
    fields: dict[str, ft.TextField],
    *,
    travel_date_control: ft.Control | None = None,
) -> ft.ResponsiveRow:
    """Lay out form controls without requiring a Page instance."""
    full_width = {"interests", "avoidances"}
    controls: list[ft.Control] = []
    for name, control in fields.items():
        if name == "travel_date" and travel_date_control is not None:
            control = travel_date_control
        control.col = {
            ft.ResponsiveRowBreakpoint.XS: 12,
            ft.ResponsiveRowBreakpoint.MD: 12 if name in full_width else 6,
        }
        controls.append(control)
    return ft.ResponsiveRow(controls=controls, spacing=12, run_spacing=12)


def _section_heading(icon: str, title: str, subtitle: str) -> ft.Row:
    return ft.Row(
        [
            ft.Container(
                content=ft.Icon(icon, color=PRIMARY, size=22),
                width=44,
                height=44,
                alignment=ft.Alignment.CENTER,
                bgcolor="#FBE7E1",
                border_radius=12,
            ),
            ft.Column(
                [
                    ft.Text(title, size=20, weight=ft.FontWeight.BOLD, color=INK),
                    ft.Text(subtitle, size=13, color=MUTED),
                ],
                spacing=2,
                tight=True,
            ),
        ],
        spacing=12,
    )


async def main(page: ft.Page) -> None:
    """Build and run the Windows travel-planning interface."""
    page.title = "个性化旅行规划 Agent"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.theme = ft.Theme(
        color_scheme=ft.ColorScheme(
            primary=PRIMARY,
            on_primary=WHITE,
            secondary=SAGE,
            on_secondary=WHITE,
            surface=SURFACE,
            on_surface=INK,
            error=ERROR,
        ),
        font_family="Segoe UI",
    )
    page.bgcolor = BACKGROUND
    page.padding = 0

    state = ConversationState()
    fields = create_form_fields()

    # Departure date: use a page-level floating panel so selecting a date never
    # changes the form layout or gets clipped by a responsive column.
    travel_date_field = fields["travel_date"]
    travel_date_field.read_only = True
    travel_date_field.suffix_icon = ft.Icons.CALENDAR_MONTH_OUTLINED
    travel_date_field.hint_text = "点击选择日期"
    today = date.today()
    first_allowed = today
    last_allowed = today + timedelta(days=15)
    selected_date = today
    view_date = today
    calendar_grid = ft.Column(spacing=4, tight=True)
    date_input = ft.TextField(
        value="",
        read_only=True,
        hint_text="请选择日期",
        prefix_icon=ft.Icons.CALENDAR_MONTH_OUTLINED,
        filled=True,
        bgcolor=FIELD_BACKGROUND,
        border_color=BORDER,
        focused_border_color=PRIMARY,
        border_radius=10,
        text_size=14,
        expand=True,
    )
    year_dd = ft.Dropdown(
        width=116,
        options=[
            ft.dropdown.Option(str(year))
            for year in range(first_allowed.year, last_allowed.year + 1)
        ],
        value=str(view_date.year),
        dense=True,
        border_color=BORDER,
    )
    month_dd = ft.Dropdown(
        width=80,
        options=[ft.dropdown.Option(str(month)) for month in range(1, 13)],
        value=str(view_date.month),
        dense=True,
        border_color=BORDER,
    )
    previous_month = ft.IconButton(icon=ft.Icons.CHEVRON_LEFT, tooltip="上个月")
    next_month = ft.IconButton(icon=ft.Icons.CHEVRON_RIGHT, tooltip="下个月")

    def _month_start(value: date) -> date:
        return value.replace(day=1)

    def _change_month(delta: int) -> None:
        nonlocal view_date
        month_index = view_date.year * 12 + view_date.month - 1 + delta
        candidate = date(month_index // 12, month_index % 12 + 1, 1)
        if _month_start(first_allowed) <= candidate <= _month_start(last_allowed):
            view_date = candidate
            _render_calendar()

    previous_month.on_click = lambda _: _change_month(-1)
    next_month.on_click = lambda _: _change_month(1)

    def _select_date(value: date) -> None:
        nonlocal selected_date
        selected_date = value
        date_input.value = value.isoformat()
        _render_calendar()

    def _render_calendar() -> None:
        year_dd.value = str(view_date.year)
        month_dd.value = str(view_date.month)
        previous_month.disabled = _month_start(view_date) <= _month_start(
            first_allowed
        )
        next_month.disabled = _month_start(view_date) >= _month_start(last_allowed)
        rows: list[ft.Control] = [
            ft.Row(
                [
                    ft.Container(
                        ft.Text(label, color=MUTED, size=12, text_align=ft.TextAlign.CENTER),
                        width=40,
                        alignment=ft.Alignment.CENTER,
                    )
                    for label in ("一", "二", "三", "四", "五", "六", "日")
                ],
                spacing=4,
            )
        ]
        for week in calendar.Calendar(firstweekday=0).monthdayscalendar(
            view_date.year, view_date.month
        ):
            cells: list[ft.Control] = []
            for day in week:
                if day == 0:
                    cells.append(ft.Container(width=40, height=36))
                    continue
                value = date(view_date.year, view_date.month, day)
                enabled = first_allowed <= value <= last_allowed
                if not enabled:
                    cells.append(
                        ft.Container(
                            ft.Text(str(day), color="#AAB2BC", size=13),
                            width=40,
                            height=36,
                            alignment=ft.Alignment.CENTER,
                        )
                    )
                    continue
                selected = value == selected_date
                cells.append(
                    ft.TextButton(
                        content=str(day),
                        width=40,
                        height=36,
                        on_click=lambda _, picked=value: _select_date(picked),
                        style=ft.ButtonStyle(
                            color=WHITE if selected else INK,
                            bgcolor=PRIMARY if selected else "transparent",
                            padding=ft.Padding.all(0),
                            shape=ft.RoundedRectangleBorder(radius=8),
                        ),
                    )
                )
            rows.append(ft.Row(cells, spacing=4))
        calendar_grid.controls = rows

    def _change_view_from_dropdown(_: ft.Event[ft.Control]) -> None:
        nonlocal view_date
        view_date = date(int(year_dd.value), int(month_dd.value), 1)
        _render_calendar()

    year_dd.on_change = _change_view_from_dropdown
    month_dd.on_change = _change_view_from_dropdown

    def _confirm_date() -> None:
        travel_date_field.value = selected_date.isoformat()
        _hide_date_panel()

    date_panel = ft.Container(
        content=ft.Column(
            [
                ft.Text("选择出发日期", size=18, weight=ft.FontWeight.W_600, color=INK),
                ft.Text("仅可选择今天至未来 15 天", size=13, color=MUTED),
                date_input,
                ft.Row(
                    [previous_month, year_dd, month_dd, next_month],
                    spacing=4,
                    alignment=ft.MainAxisAlignment.CENTER,
                ),
                calendar_grid,
                ft.Row(
                    [
                        ft.OutlinedButton(
                            "取消",
                            height=40,
                            expand=True,
                            on_click=lambda _: _hide_date_panel(),
                        ),
                        ft.FilledButton(
                            "确定",
                            height=40,
                            expand=True,
                            on_click=lambda _: _confirm_date(),
                        ),
                    ],
                    spacing=8,
                ),
            ],
            spacing=10,
            tight=True,
        ),
        width=380,
        padding=12,
        bgcolor=SURFACE,
        border=ft.Border.all(1, BORDER),
        border_radius=14,
        shadow=ft.BoxShadow(
            blur_radius=18,
            color="#33000000",
            offset=ft.Offset(0, 6),
        ),
        visible=False,
    )

    def _hide_date_panel() -> None:
        date_panel.visible = False
        page.update()

    def _show_date_panel(_: ft.Event[ft.Control]) -> None:
        nonlocal selected_date, view_date
        selected_date = (
            date.fromisoformat(travel_date_field.value)
            if travel_date_field.value
            else today
        )
        view_date = selected_date
        date_input.value = travel_date_field.value or ""
        _render_calendar()
        panel_width = 380
        panel_height = 500
        page_width = page.width or 1280
        page_height = page.height or 720
        if page_width >= 900:
            form_width = (page_width - 40) * 5 / 12
            date_panel.left = 40 + (form_width - 40) / 2
        else:
            date_panel.left = 40
        date_panel.left = max(16, min(date_panel.left, page_width - panel_width - 16))
        date_panel.top = max(16, min(450, page_height - panel_height - 16))
        date_panel.visible = True
        page.update()

    page.overlay.append(date_panel)
    travel_date_field.on_click = _show_date_panel
    form_panel = build_form_panel(fields)

    service_url = ft.TextField(
        label="Agent Server",
        value="http://127.0.0.1:2024",
        expand=True,
        filled=True,
        bgcolor=FIELD_BACKGROUND,
        border_color=BORDER,
        focused_border_color=PRIMARY,
        border_radius=12,
        text_size=14,
        label_style=ft.TextStyle(color=MUTED, size=13),
    )
    user_id = ft.TextField(
        label="旅行档案 ID",
        value=state.user_id,
        expand=True,
        filled=True,
        bgcolor=FIELD_BACKGROUND,
        border_color=BORDER,
        focused_border_color=PRIMARY,
        border_radius=12,
        text_size=14,
        label_style=ft.TextStyle(color=MUTED, size=13),
    )
    thread_text = ft.Text(
        f"当前线程：{state.thread_id}", selectable=True, size=12, color=MUTED
    )
    error_text = ft.Text(
        color=ERROR,
        size=13,
        weight=ft.FontWeight.W_500,
        selectable=True,
    )
    error_banner = ft.Container(
        content=ft.Row(
            [
                ft.Icon(ft.Icons.ERROR_OUTLINE, color=ERROR, size=20),
                error_text,
            ]
        ),
        padding=ft.Padding.symmetric(horizontal=14, vertical=10),
        bgcolor=ERROR_BACKGROUND,
        border=ft.Border.all(1, "#F4B4AC"),
        border_radius=12,
        visible=False,
    )
    chat = ft.ListView(
        height=640, spacing=14, auto_scroll=True, padding=4
    )
    follow_up = ft.TextField(
        label="继续对话",
        hint_text="追问行程、补充偏好或反馈旅行体验",
        multiline=True,
        min_lines=1,
        max_lines=4,
        expand=True,
        filled=True,
        bgcolor=FIELD_BACKGROUND,
        border_color=BORDER,
        focused_border_color=PRIMARY,
        border_radius=14,
        label_style=ft.TextStyle(color=MUTED, size=13),
    )
    running = False
    status_messages = (
        "思考中",
        "搜索中",
        "整理资料中",
        "设计中",
        "核验中",
        "生成说明中",
    )
    loading_message: ft.Container | None = None
    loading_text: ft.Text | None = None
    loading_task: asyncio.Task[None] | None = None

    async def open_link(event: ft.Event[ft.Markdown]) -> None:
        if not is_safe_source_url(event.data):
            error_text.value = "仅允许打开 HTTP/HTTPS 来源链接"
            error_banner.visible = True
            page.update()
            return
        await page.launch_url(event.data)

    def add_message(role: str, text: str) -> None:
        is_user = role == "user"
        content: ft.Control = (
            ft.Text(text, selectable=True, color=INK, size=14)
            if is_user
            else ft.Markdown(
                value=text,
                selectable=True,
                extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                on_tap_link=open_link,
            )
        )
        chat.controls.append(
            ft.Container(
                content=ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Container(
                                    content=ft.Icon(
                                        ft.Icons.PERSON_OUTLINE
                                        if is_user
                                        else ft.Icons.AUTO_AWESOME_OUTLINED,
                                        color=WHITE if is_user else SAGE,
                                        size=16,
                                    ),
                                    width=28,
                                    height=28,
                                    alignment=ft.Alignment.CENTER,
                                    bgcolor=PRIMARY if is_user else "#E6EEE8",
                                    border_radius=8,
                                ),
                                ft.Text(
                                    "你" if is_user else "AI 旅行助手",
                                    weight=ft.FontWeight.W_600,
                                    size=12,
                                    color=INK,
                                ),
                            ],
                            spacing=8,
                            alignment=(
                                ft.MainAxisAlignment.END
                                if is_user
                                else ft.MainAxisAlignment.START
                            ),
                        ),
                        content,
                    ],
                    spacing=8,
                    tight=True,
                ),
                padding=14,
                border_radius=16,
                bgcolor="#FCE9E4" if is_user else WHITE,
                border=ft.Border.all(1, "#F3C8BF" if is_user else BORDER),
                margin=ft.Margin.only(
                    left=56 if is_user else 0,
                    right=0 if is_user else 56,
                ),
            )
        )

    def add_loading_message() -> None:
        nonlocal loading_message, loading_text
        loading_text = ft.Text(
            status_messages[0], color=MUTED, size=14, weight=ft.FontWeight.W_500
        )
        loading_message = ft.Container(
            content=ft.Row(
                [
                    ft.ProgressRing(
                        width=18, height=18, stroke_width=2, color=PRIMARY
                    ),
                    loading_text,
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            padding=14,
            border_radius=16,
            bgcolor=WHITE,
            border=ft.Border.all(1, BORDER),
            margin=ft.Margin.only(right=56),
        )
        chat.controls.append(loading_message)

    async def rotate_loading_message() -> None:
        index = 0
        while loading_text is not None and running:
            loading_text.value = status_messages[index % len(status_messages)]
            page.update()
            index += 1
            await asyncio.sleep(1.2)

    def remove_loading_message() -> None:
        nonlocal loading_message, loading_text, loading_task
        if loading_task is not None:
            loading_task.cancel()
            loading_task = None
        if loading_message is not None and loading_message in chat.controls:
            chat.controls.remove(loading_message)
        loading_message = None
        loading_text = None

    submit_trip: ft.FilledButton
    send_follow_up: ft.IconButton
    switch_user_button: ft.OutlinedButton
    new_conversation_button: ft.OutlinedButton

    async def send(
        message: str, trip_request: TripPlanRequest | None = None
    ) -> None:
        nonlocal loading_task, running
        if running:
            return
        url = (service_url.value or "").strip()
        if not url:
            error_text.value = "Agent Server 地址不能为空"
            error_banner.visible = True
            page.update()
            return
        running = True
        submit_trip.disabled = True
        send_follow_up.disabled = True
        follow_up.disabled = True
        switch_user_button.disabled = True
        new_conversation_button.disabled = True
        error_banner.visible = False
        add_message("user", message)
        add_loading_message()
        page.update()
        loading_task = asyncio.create_task(rotate_loading_message())
        try:
            result = await run_chat(
                url,
                state.user_id,
                state.thread_id,
                message,
                trip_request=trip_request,
            )
            if isinstance(result, MessageResult):
                add_message("assistant", result.content)
            elif isinstance(result, TripPlanResult):
                js_key = os.environ.get("AMAP_JS_KEY", "")
                security_code = os.environ.get("AMAP_JS_SECURITY_CODE", "")
                # flet_webview load_html works only on mobile/macOS; on web and
                # Windows/Linux open the map in a new browser tab instead.
                web_like = page.web or page.platform in (
                    ft.PagePlatform.WINDOWS,
                    ft.PagePlatform.LINUX,
                )
                map_url: str | None = None
                on_open_map = None
                if web_like:
                    map_url = publish_map(
                        build_map_html(result.plan, js_key, security_code)
                    )

                    async def open_map(_: ft.Event[ft.Control]) -> None:
                        await page.launch_url(map_url)

                    on_open_map = open_map
                plan_control, map_view, map_html = build_trip_plan_view(
                    result.plan,
                    js_key,
                    security_code,
                    markdown=result.explanation or result.markdown,
                    on_tap_link=open_link,
                    map_url=map_url,
                    on_open_map=on_open_map,
                )
                chat.controls.append(plan_control)
                page.update()
                if map_view is not None:
                    await map_view.load_html(map_html)
                try:
                    chat.scroll_to(offset=-1, duration=300)
                except Exception:
                    # Web build does not support programmatic scrolling.
                    pass
        except Exception as exc:  # GUI boundary: keep the window usable on service errors.
            error_text.value = f"请求失败：{exc}"
            error_banner.visible = True
        finally:
            remove_loading_message()
            running = False
            submit_trip.disabled = False
            send_follow_up.disabled = False
            follow_up.disabled = False
            switch_user_button.disabled = False
            new_conversation_button.disabled = False
            page.update()

    async def handle_trip(_: ft.Event[ft.FilledButton]) -> None:
        try:
            request = build_trip_request(
                TripForm(**{name: control.value or "" for name, control in fields.items()})
            )
            await send(summarize_trip_request(request), trip_request=request)
        except ValueError as exc:
            error_text.value = str(exc)
            error_banner.visible = True
            page.update()

    async def handle_follow_up(_: ft.Event[ft.Control]) -> None:
        if running:
            return
        message = (follow_up.value or "").strip()
        if not message:
            return
        follow_up.value = ""
        await send(message)

    def reset_chat(message: str) -> None:
        chat.controls.clear()
        add_message("assistant", message)
        thread_text.value = f"当前线程：{state.thread_id}"
        error_banner.visible = False
        page.update()

    def handle_new_conversation(_: ft.Event[ft.Button]) -> None:
        state.new_conversation()
        reset_chat("已新建对话，将继续使用当前旅行档案的长期偏好。")

    def handle_switch_user(_: ft.Event[ft.Button]) -> None:
        try:
            state.switch_user(user_id.value or "")
            user_id.value = state.user_id
            reset_chat(f"已切换到旅行档案 `{state.user_id}`。")
        except ValueError as exc:
            error_text.value = str(exc)
            error_banner.visible = True
            page.update()

    submit_trip = ft.FilledButton(
        content="生成旅行计划",
        icon=ft.Icons.ROUTE_OUTLINED,
        on_click=handle_trip,
        height=48,
        expand=True,
        style=ft.ButtonStyle(
            bgcolor=PRIMARY,
            color=WHITE,
            shape=ft.RoundedRectangleBorder(radius=12),
            overlay_color=PRIMARY_DARK,
        ),
    )
    send_follow_up = ft.IconButton(
        icon=ft.Icons.SEND_ROUNDED,
        tooltip="发送",
        on_click=handle_follow_up,
        width=48,
        height=48,
        style=ft.ButtonStyle(
            bgcolor=INK,
            color=WHITE,
            shape=ft.RoundedRectangleBorder(radius=14),
        ),
    )
    secondary_button_style = ft.ButtonStyle(
        color=INK,
        side=ft.BorderSide(1, BORDER),
        shape=ft.RoundedRectangleBorder(radius=12),
        padding=ft.Padding.symmetric(horizontal=16, vertical=12),
    )
    switch_user_button = ft.OutlinedButton(
        content="切换档案",
        icon=ft.Icons.SWITCH_ACCOUNT_OUTLINED,
        on_click=handle_switch_user,
        height=44,
        style=secondary_button_style,
    )
    new_conversation_button = ft.OutlinedButton(
        content="新建对话",
        icon=ft.Icons.ADD_COMMENT_OUTLINED,
        on_click=handle_new_conversation,
        height=44,
        style=secondary_button_style,
    )
    follow_up.on_submit = handle_follow_up

    profile_bar = ft.Container(
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(ft.Icons.TUNE_ROUNDED, color=SAGE, size=20),
                        ft.Text(
                            "工作台设置",
                            color=INK,
                            size=15,
                            weight=ft.FontWeight.W_600,
                        ),
                        ft.Container(expand=True),
                        ft.Container(
                            content=thread_text,
                            padding=ft.Padding.symmetric(horizontal=12, vertical=7),
                            bgcolor=SURFACE_MUTED,
                            border_radius=20,
                        ),
                    ]
                ),
                ft.ResponsiveRow(
                    controls=[
                        ft.Container(
                            content=service_url,
                            col={
                                ft.ResponsiveRowBreakpoint.XS: 12,
                                ft.ResponsiveRowBreakpoint.LG: 5,
                            },
                        ),
                        ft.Container(
                            content=user_id,
                            col={
                                ft.ResponsiveRowBreakpoint.XS: 12,
                                ft.ResponsiveRowBreakpoint.LG: 3,
                            },
                        ),
                        ft.Container(
                            content=ft.Row(
                                [switch_user_button, new_conversation_button],
                                spacing=8,
                                wrap=True,
                            ),
                            col={
                                ft.ResponsiveRowBreakpoint.XS: 12,
                                ft.ResponsiveRowBreakpoint.LG: 4,
                            },
                        ),
                    ],
                    spacing=12,
                    run_spacing=8,
                ),
            ],
            spacing=12,
        ),
        padding=16,
        bgcolor=SURFACE,
        border=ft.Border.all(1, BORDER),
        border_radius=18,
    )

    form_content = ft.Column(
        [
            _section_heading(
                ft.Icons.MAP_OUTLINED,
                "旅行需求",
                "填写行程与偏好，必填项已标记 *",
            ),
            ft.Divider(height=1, color=BORDER),
            form_panel,
            ft.Row([submit_trip], spacing=12),
        ],
        spacing=16,
        scroll=ft.ScrollMode.AUTO,
    )
    form_card = ft.Container(
        content=form_content,
        padding=20,
        bgcolor=SURFACE,
        border=ft.Border.all(1, BORDER),
        border_radius=20,
        shadow=ft.BoxShadow(
            blur_radius=24,
            color="#12172B48",
            offset=ft.Offset(0, 8),
        ),
        col={ft.ResponsiveRowBreakpoint.XS: 12, ft.ResponsiveRowBreakpoint.LG: 5},
    )
    chat_content = ft.Column(
        [
            _section_heading(
                ft.Icons.AUTO_AWESOME_OUTLINED,
                "AI 行程对话",
                "行程、交通、个人偏好与来源会在这里展示",
            ),
            ft.Divider(height=1, color=BORDER),
            chat,
            ft.Container(
                content=ft.Row(
                    [follow_up, send_follow_up],
                    spacing=10,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=10,
                bgcolor=SURFACE_MUTED,
                border_radius=16,
                border=ft.Border.all(1, BORDER),
            ),
        ],
        spacing=16,
        expand=True,
    )
    chat_card = ft.Container(
        content=chat_content,
        padding=20,
        bgcolor=SURFACE,
        border=ft.Border.all(1, BORDER),
        border_radius=20,
        shadow=ft.BoxShadow(
            blur_radius=24,
            color="#12172B48",
            offset=ft.Offset(0, 8),
        ),
        col={ft.ResponsiveRowBreakpoint.XS: 12, ft.ResponsiveRowBreakpoint.LG: 7},
    )
    hero = ft.Container(
        content=ft.ResponsiveRow(
            [
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Container(
                                content=ft.Icon(
                                    ft.Icons.EXPLORE_OUTLINED,
                                    color=WHITE,
                                    size=28,
                                ),
                                width=52,
                                height=52,
                                alignment=ft.Alignment.CENTER,
                                bgcolor=PRIMARY,
                                border_radius=16,
                            ),
                            ft.Column(
                                [
                                    ft.Text(
                                        "TRAVEL STUDIO",
                                        size=11,
                                        color=PRIMARY_DARK,
                                        weight=ft.FontWeight.BOLD,
                                    ),
                                    ft.Text(
                                        "个性化旅行规划 Agent",
                                        size=28,
                                        color=INK,
                                        weight=ft.FontWeight.BOLD,
                                    ),
                                    ft.Text(
                                        "让每一次行程记住你的节奏、口味与预算",
                                        size=14,
                                        color=MUTED,
                                    ),
                                ],
                                spacing=2,
                                tight=True,
                            ),
                        ],
                        spacing=14,
                    ),
                    col={
                        ft.ResponsiveRowBreakpoint.XS: 12,
                        ft.ResponsiveRowBreakpoint.MD: 8,
                    },
                ),
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.MEMORY_OUTLINED, color=SAGE, size=18),
                            ft.Text(
                                "跨会话旅行记忆",
                                color=INK,
                                size=13,
                                weight=ft.FontWeight.W_600,
                            ),
                        ],
                        spacing=8,
                        alignment=ft.MainAxisAlignment.CENTER,
                    ),
                    padding=ft.Padding.symmetric(horizontal=16, vertical=12),
                    bgcolor="#E5EEE7",
                    border=ft.Border.all(1, "#C8D8CC"),
                    border_radius=24,
                    col={
                        ft.ResponsiveRowBreakpoint.XS: 12,
                        ft.ResponsiveRowBreakpoint.MD: 4,
                    },
                ),
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            run_spacing=12,
        ),
        padding=20,
        gradient=ft.LinearGradient(
            colors=["#FFF9F0", "#F1E5D4"],
            begin=ft.Alignment.TOP_LEFT,
            end=ft.Alignment.BOTTOM_RIGHT,
        ),
        border=ft.Border.all(1, "#E7D8C4"),
        border_radius=20,
    )

    workspace = ft.Container(expand=True)
    root_content = ft.Column(
        [
            hero,
            profile_bar,
            error_banner,
            workspace,
        ],
        spacing=16,
        expand=True,
    )

    def update_workspace(_: ft.PageResizeEvent | None = None) -> None:
        # Always allow the page itself to scroll; the chat list scrolls
        # internally within its fixed height.
        page.scroll = ft.ScrollMode.AUTO
        if (page.width or 1280) < 900:
            root_content.expand = False
            workspace.expand = False
            form_content.scroll = None
            chat_card.height = 640
            workspace.content = ft.Column(
                [form_card, chat_card],
                spacing=16,
            )
        else:
            root_content.expand = True
            workspace.expand = True
            form_content.scroll = ft.ScrollMode.AUTO
            chat_card.height = None
            workspace.content = ft.ResponsiveRow(
                controls=[form_card, chat_card],
                spacing=16,
                run_spacing=16,
                expand=True,
            )
        if _ is not None:
            page.update()

    update_workspace()
    page.on_resize = update_workspace
    add_message("assistant", "填写左侧需求生成行程，也可以在下方直接补充偏好或反馈。")
    page.add(
        ft.SafeArea(
            ft.Container(
                content=root_content,
                padding=20,
            )
        )
    )


if __name__ == "__main__":
    ft.run(main, view=ft.AppView.WEB_BROWSER)
