"""Typed form conversion and conversation state for the Flet Web app."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from uuid import uuid4

from travel_domain.models import TripPlanRequest


@dataclass(slots=True)
class TripForm:
    """Values collected by the trip-planning form."""

    destination: str = ""
    departure: str = ""
    arrival: str = ""
    travel_date: str = ""
    days: str | int = ""
    budget: str = ""
    pace: str = ""
    interests: str = ""
    transport: str = ""
    accommodation: str = ""
    food: str = ""
    avoidances: str = ""


def _split_values(value: str) -> list[str]:
    return [item.strip() for item in value.replace("，", ",").split(",") if item.strip()]


def build_trip_request(
    form: TripForm, *, today: date | None = None
) -> TripPlanRequest:
    """Validate form controls and return the public planning contract."""
    required = {
        "目的地": form.destination,
        "出发站": form.departure,
        "到达站": form.arrival,
        "出发日期": form.travel_date,
        "旅行天数": form.days,
    }
    missing = [label for label, value in required.items() if not str(value).strip()]
    if missing:
        raise ValueError(f"请填写：{'、'.join(missing)}")

    travel_date_text = str(form.travel_date).strip()
    try:
        selected_date = date.fromisoformat(travel_date_text)
    except ValueError as exc:
        raise ValueError("出发日期必须使用 YYYY-MM-DD 格式") from exc
    if selected_date.isoformat() != travel_date_text:
        raise ValueError("出发日期必须使用 YYYY-MM-DD 格式")

    try:
        days = int(str(form.days).strip())
    except ValueError as exc:
        raise ValueError("旅行天数必须是正整数") from exc
    if days <= 0:
        raise ValueError("旅行天数必须是正整数")

    current_date = today or date.today()
    if not current_date <= selected_date <= current_date + timedelta(days=15):
        raise ValueError("出发日期必须在今天至未来 15 天内")

    budget_text = form.budget.replace("元", "").strip()
    budget = float(budget_text) if budget_text else None
    return TripPlanRequest(
        destination=form.destination.strip(),
        departure_station=form.departure.strip(),
        arrival_station=form.arrival.strip(),
        start_date=selected_date,
        days=days,
        budget=budget,
        pace=form.pace.strip() or None,
        interests=_split_values(form.interests),
        transport_preferences=_split_values(form.transport),
        accommodation=form.accommodation.strip() or None,
        food_preferences=_split_values(form.food),
        avoidances=_split_values(form.avoidances),
    )


def summarize_trip_request(request: TripPlanRequest) -> str:
    """Create the user-visible message accompanying a typed planning request."""
    lines = [
        f"请生成{request.destination}{request.days}日旅行计划："
        f"{request.departure_station}到{request.arrival_station}，"
        f"{request.start_date.isoformat()}出发。"
    ]
    values = (
        ("预算", f"{request.budget:g}元" if request.budget else ""),
        ("节奏", request.pace or ""),
        ("兴趣", "、".join(request.interests)),
        ("交通", "、".join(request.transport_preferences)),
        ("住宿", request.accommodation or ""),
        ("饮食", "、".join(request.food_preferences)),
        ("避雷", "、".join(request.avoidances)),
    )
    lines.extend(f"{label}：{value}" for label, value in values if value)
    return "\n".join(lines)


@dataclass(slots=True)
class ConversationState:
    """Identify the current user profile and conversation thread."""

    user_id: str = "demo-user"
    thread_id: str = field(default_factory=lambda: str(uuid4()))

    def new_conversation(self) -> str:
        """Start a new thread while keeping the current user profile."""
        self.thread_id = str(uuid4())
        return self.thread_id

    def switch_user(self, new_user_id: str) -> str:
        """Switch profiles and start an isolated conversation thread."""
        user_id = new_user_id.strip()
        if not user_id:
            raise ValueError("旅行档案 ID 不能为空")
        self.user_id = user_id
        return self.new_conversation()
