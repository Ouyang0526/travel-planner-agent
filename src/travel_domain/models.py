"""Pydantic contracts shared by the graph, tools, GUI, and evaluator."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator


class ContractModel(BaseModel):
    """Reject fields that are absent from the public contract."""

    model_config = ConfigDict(extra="forbid")


class GeoPoint(ContractModel):
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)


class ToolMeta(ContractModel):
    provider: str
    source: str
    queried_at: datetime
    latency_ms: int = Field(ge=0)
    request_id: str | None = None


class SourceRef(ContractModel):
    source_id: str
    provider: str
    title: str
    url: str | None = None
    queried_at: datetime


class GuideSource(ContractModel):
    source_id: str
    title: str
    summary: str
    url: str
    score: float | None = None


class GuideSearchResult(ContractModel):
    query: str
    sources: list[GuideSource]
    meta: ToolMeta


class TrainSeat(ContractModel):
    seat_name: str
    price: float | None = Field(default=None, ge=0)
    availability: str | None = None


class TrainOption(ContractModel):
    train_no: str
    departure_station: str
    arrival_station: str
    departure_time: str
    arrival_time: str
    duration: str
    seats: list[TrainSeat] = Field(default_factory=list)
    source_id: str


class TrainSearchResult(ContractModel):
    departure: str
    arrival: str
    travel_date: date
    trains: list[TrainOption]
    notice: str
    meta: ToolMeta


class PoiOption(ContractModel):
    poi_id: str
    name: str
    address: str
    # The Amap text-search tool returns POIs without coordinates; locations are
    # filled by the detail tool for selected POIs.
    location: GeoPoint | None = None
    category: str | None = None
    rating: float | None = Field(default=None, ge=0, le=5)
    source_id: str


class PoiSearchResult(ContractModel):
    query: str
    city: str
    pois: list[PoiOption]
    meta: ToolMeta


class HotelSearchResult(ContractModel):
    query: str
    city: str
    hotels: list[PoiOption]
    meta: ToolMeta


class WeatherDay(ContractModel):
    weather_date: date
    day_weather: str
    night_weather: str
    min_temperature: int | None = None
    max_temperature: int | None = None
    source_id: str


class WeatherResult(ContractModel):
    city: str
    forecasts: list[WeatherDay]
    meta: ToolMeta


class RouteResult(ContractModel):
    origin_poi_id: str
    destination_poi_id: str
    mode: Literal["walk", "transit"]
    distance_meters: int = Field(ge=0)
    duration_seconds: int = Field(ge=0)
    steps: list[str] = Field(default_factory=list)
    polyline: list[GeoPoint] = Field(default_factory=list)
    source_id: str
    meta: ToolMeta


class TripPlanRequest(ContractModel):
    destination: str = Field(min_length=1)
    departure_station: str = Field(min_length=1)
    arrival_station: str = Field(min_length=1)
    start_date: date
    days: int = Field(gt=0, le=15)
    budget: float | None = Field(default=None, gt=0)
    pace: str | None = None
    interests: list[str] = Field(default_factory=list)
    transport_preferences: list[str] = Field(default_factory=list)
    accommodation: str | None = None
    food_preferences: list[str] = Field(default_factory=list)
    avoidances: list[str] = Field(default_factory=list)

    @field_validator("start_date")
    @classmethod
    def validate_start_date(cls, value: date) -> date:
        today = date.today()
        if not today <= value <= today + timedelta(days=15):
            raise ValueError("出发日期必须在今天至未来 15 天内")
        return value


class DraftActivity(ContractModel):
    poi_id: str
    start_time: time
    end_time: time
    notes: str = ""


class DraftDayPlan(ContractModel):
    plan_date: date
    activities: list[DraftActivity]


class BudgetItem(ContractModel):
    category: Literal["train", "hotel", "food", "ticket", "local_transport"]
    amount: float = Field(ge=0)
    estimated: bool
    description: str


class TripPlanDraft(ContractModel):
    selected_train_no: str | None = None
    selected_hotel_id: str
    days: list[DraftDayPlan]
    budget_items: list[BudgetItem]
    preferences_used: list[str]


class IntentResult(ContractModel):
    """Outcome of detecting whether a chat message asks to update the plan."""

    should_update: bool
    updated_request: TripPlanRequest | None = None


class Activity(ContractModel):
    poi_id: str
    name: str
    address: str
    location: GeoPoint
    category: str | None = None
    start_time: time
    end_time: time
    notes: str = ""
    source_id: str


class RouteLeg(ContractModel):
    origin_poi_id: str
    destination_poi_id: str
    mode: Literal["walk", "transit"]
    distance_meters: int
    duration_seconds: int
    steps: list[str]
    polyline: list[GeoPoint]
    source_id: str


class DayPlan(ContractModel):
    plan_date: date
    activities: list[Activity]
    routes: list[RouteLeg]
    weather: WeatherDay | None = None
    hotel: PoiOption | None = None


class BudgetBreakdown(ContractModel):
    items: list[BudgetItem]
    total: float = Field(ge=0)
    limit: float | None = Field(default=None, gt=0)


class PlanWarning(ContractModel):
    code: str
    message: str
    related_day: date | None = None


class ReviewEvidence(ContractModel):
    """Traceable basis for one reviewer warning."""

    kind: Literal["preference", "source", "request"]
    ref: str
    detail: str = ""


class PlanReview(ContractModel):
    """Soft review produced by the DeepSeek critic after deterministic validation."""

    rating: float = Field(ge=0, le=5)
    warnings: list[PlanWarning] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    evidence: list[ReviewEvidence] = Field(default_factory=list)
    severe: bool = False


class TripPlan(ContractModel):
    destination: str
    start_date: date
    end_date: date
    days: list[DayPlan]
    intercity_transport: list[TrainOption]
    budget: BudgetBreakdown
    preferences_used: list[str]
    sources: list[SourceRef]
    warnings: list[PlanWarning] = Field(default_factory=list)
    generated_at: datetime


class MessageResult(ContractModel):
    kind: Literal["message"] = "message"
    content: str


class TripPlanResult(ContractModel):
    kind: Literal["trip_plan"] = "trip_plan"
    plan: TripPlan
    markdown: str
    # Human-readable explanation of the plan: requirement coverage, potential
    # issues, and suggestions grounded in the researched guides.
    explanation: str = ""


ChatResult = Annotated[MessageResult | TripPlanResult, Field(discriminator="kind")]
CHAT_RESULT_ADAPTER = TypeAdapter(ChatResult)


class PlanValidationError(ValueError):
    """Describe deterministic violations in a generated plan."""

    def __init__(self, violations: list[str]) -> None:
        self.violations = violations
        super().__init__("PLAN_VALIDATION_FAILED: " + "; ".join(violations))
