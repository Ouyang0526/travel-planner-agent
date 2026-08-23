"""Dual-path conversational and structured travel-planning graph."""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph_sdk import get_client
from typing_extensions import Annotated, NotRequired, TypedDict

from chatbot.amap_mcp import amap_gateway
from chatbot.configuration import ChatConfigurable, create_chat_model
from chatbot.logging_config import safe_exception_message
from chatbot.prompts import CRITIC_SYSTEM_PROMPT, EXPLAIN_PROMPT, INTENT_PROMPT
from chatbot.tools import (
    SHANGHAI_TZ,
    TOOLS,
    query_train_schedule_result,
    search_travel_guides_result,
)
from chatbot.utils import format_memories
from memory_graph import vector_store
from travel_domain.models import (
    GuideSearchResult,
    HotelSearchResult,
    IntentResult,
    MessageResult,
    PlanReview,
    PlanWarning,
    PoiOption,
    PoiSearchResult,
    RouteResult,
    ToolMeta,
    TrainSearchResult,
    TripPlan,
    TripPlanDraft,
    TripPlanRequest,
    TripPlanResult,
    WeatherResult,
)
from travel_domain.planning import (
    build_trip_plan,
    merge_plan_warnings,
    render_trip_plan_markdown,
    validate_trip_plan,
)

logger = logging.getLogger("travel_agent.chatbot.graph")


class ChatState(TypedDict):
    """State shared by the conversation and structured planning paths."""

    messages: Annotated[list[AnyMessage], add_messages]
    trip_request: NotRequired[dict[str, Any] | None]
    result: NotRequired[dict[str, Any]]
    memories: NotRequired[str]
    guides: NotRequired[dict[str, Any]]
    trains: NotRequired[dict[str, Any]]
    pois: NotRequired[dict[str, Any]]
    hotels: NotRequired[dict[str, Any]]
    weather: NotRequired[dict[str, Any]]
    draft: NotRequired[dict[str, Any]]
    detailed_pois: NotRequired[list[dict[str, Any]]]
    routes: NotRequired[list[dict[str, Any]]]
    plan: NotRequired[dict[str, Any]]
    violations: NotRequired[list[str]]
    revision_count: NotRequired[int]
    review: NotRequired[dict[str, Any]]
    explanation: NotRequired[str]
    last_request: NotRequired[dict[str, Any] | None]


async def _recall(state: ChatState) -> str:
    """Recall user memories from the persistent Chroma vector store."""
    configurable = ChatConfigurable.from_context()
    user_messages = [
        str(message.content)
        for message in state["messages"]
        if isinstance(message, HumanMessage)
    ]
    items = await vector_store.search_memories(
        configurable.user_id,
        "\n".join(user_messages[-3:]),
        limit=10,
    )
    return format_memories(items)


async def bot(state: ChatState) -> dict[str, list[AnyMessage]]:
    """Recall user memories and let the selected chat model answer or call tools."""
    configurable = ChatConfigurable.from_context()
    prompt = configurable.system_prompt.format(
        user_info=await _recall(state),
        time=datetime.datetime.now(SHANGHAI_TZ).isoformat(timespec="seconds"),
    )
    response = await create_chat_model().bind_tools(TOOLS).ainvoke(
        [{"role": "system", "content": prompt}, *state["messages"]]
    )
    return {"messages": [response]}


def finalize_message(state: ChatState) -> dict[str, dict[str, Any]]:
    """Convert the latest chat answer to the public MessageResult contract."""
    answer = next(
        message for message in reversed(state["messages"]) if isinstance(message, AIMessage)
    )
    result = MessageResult(content=str(answer.content))
    return {"result": result.model_dump(mode="json")}


def validate_request(state: ChatState) -> dict[str, Any]:
    """Validate and normalize the structured planning input."""
    request = TripPlanRequest.model_validate(state["trip_request"])
    return {"trip_request": request.model_dump(mode="json"), "revision_count": 0}


async def recall_planning_memories(state: ChatState) -> dict[str, str]:
    """Load user-scoped memories for the planning prompt."""
    return {"memories": await _recall(state)}


async def research_guides(state: ChatState) -> dict[str, dict[str, Any]]:
    """Search public travel-guide evidence."""
    request = TripPlanRequest.model_validate(state["trip_request"])
    try:
        result = await search_travel_guides_result(
            request.destination, " ".join(request.interests)
        )
    except Exception as exc:
        logger.error("Travel guide search failed: %s", type(exc).__name__)
        raise
    return {"guides": result.model_dump(mode="json")}


async def research_trains(state: ChatState) -> dict[str, dict[str, Any]]:
    """Query intercity train evidence."""
    request = TripPlanRequest.model_validate(state["trip_request"])
    try:
        result = await query_train_schedule_result(
            request.departure_station, request.arrival_station, request.start_date
        )
    except Exception as exc:
        logger.error(
            "Juhe train search failed; train planning will be skipped: %s",
            safe_exception_message(exc),
        )
        result = TrainSearchResult(
            departure=request.departure_station,
            arrival=request.arrival_station,
            travel_date=request.start_date,
            trains=[],
            notice=f"聚合数据车次查询失败，已跳过车次规划：{exc}",
            meta=ToolMeta(
                provider="juhe",
                source="https://apis.juhe.cn/fapigw/train/query",
                queried_at=datetime.datetime.now(SHANGHAI_TZ),
                latency_ms=0,
            ),
        )
    return {"trains": result.model_dump(mode="json")}


async def research_pois(state: ChatState) -> dict[str, dict[str, Any]]:
    """Search destination POI candidates through Amap MCP."""
    request = TripPlanRequest.model_validate(state["trip_request"])
    keywords = " ".join([*request.interests, request.pace or "", "景点"]).strip()
    try:
        result = await amap_gateway.search_pois(request.destination, keywords)
    except Exception as exc:
        logger.error("Amap POI search failed: %s", type(exc).__name__)
        raise
    return {"pois": result.model_dump(mode="json")}


async def research_hotels(state: ChatState) -> dict[str, dict[str, Any]]:
    """Search hotel POIs through Amap MCP."""
    request = TripPlanRequest.model_validate(state["trip_request"])
    keywords = f"{request.accommodation or ''} 酒店".strip()
    try:
        result = await amap_gateway.search_pois(
            request.destination, keywords, hotels=True
        )
    except Exception as exc:
        logger.error("Amap hotel search failed: %s", type(exc).__name__)
        raise
    return {"hotels": result.model_dump(mode="json")}


async def research_weather(state: ChatState) -> dict[str, dict[str, Any]]:
    """Query destination forecasts through Amap MCP."""
    request = TripPlanRequest.model_validate(state["trip_request"])
    try:
        result = await amap_gateway.query_weather(request.destination)
    except Exception as exc:
        logger.error("Amap weather query failed: %s", type(exc).__name__)
        raise
    return {"weather": result.model_dump(mode="json")}


def _planning_context(state: ChatState) -> str:
    values = {
        "request": state["trip_request"],
        "memories": state.get("memories", ""),
        "guides": state["guides"],
        "trains": state["trains"],
        "pois": state["pois"],
        "hotels": state["hotels"],
        "weather": state["weather"],
    }
    return json.dumps(values, ensure_ascii=False)


async def generate_draft(state: ChatState) -> dict[str, dict[str, Any]]:
    """Use fixed Qwen structured output to select only researched entities."""
    prompt = (
        "请以 JSON 格式输出结构化旅行草案（顶层直接是以下字段，不要包裹在其他对象中）：\n"
        '{"selected_train_no": "<车次号或null>", "selected_hotel_id": "<酒店poi_id>", '
        '"days": [{"plan_date": "YYYY-MM-DD", "activities": [{"poi_id": "<景点poi_id>", '
        '"start_time": "HH:MM", "end_time": "HH:MM", "notes": "说明"}]}], '
        '"budget_items": [{"category": "hotel|food|ticket|local_transport|train", '
        '"amount": 0, "estimated": true, "description": "说明"}], '
        '"preferences_used": ["偏好"]}\n'
        "只能引用输入中存在的 train_no、poi_id 和酒店 poi_id；"
        "日期数量必须等于 days；每天活动按时间递增并为相邻活动留出换乘时间；"
        "预算生成住宿、餐饮、门票、市内交通和可选火车估算，所有估算项 estimated=true。\n"
        + _planning_context(state)
    )
    try:
        draft = await create_chat_model("qwen").with_structured_output(
            TripPlanDraft, method="json_mode"
        ).ainvoke(prompt)
    except Exception as exc:
        logger.error("Structured draft generation failed: %s", type(exc).__name__)
        raise
    return {"draft": draft.model_dump(mode="json")}


async def enrich_selected_pois(state: ChatState) -> dict[str, Any]:
    """Fetch details for POIs selected by the structured draft."""
    draft = TripPlanDraft.model_validate(state["draft"])
    researched_ids = {item["poi_id"] for item in state["pois"]["pois"]}
    selected_ids_before_filter = {
        activity.poi_id for day in draft.days for activity in day.activities
    }
    filtered_count = len(selected_ids_before_filter - researched_ids)
    if filtered_count:
        logger.warning(
            "Structured draft contained %d unresearched POI reference(s); filtered",
            filtered_count,
        )
    draft = draft.model_copy(
        update={
            "days": [
                day.model_copy(
                    update={
                        "activities": [
                            activity
                            for activity in day.activities
                            if activity.poi_id in researched_ids
                        ]
                    }
                )
                for day in draft.days
            ]
        }
    )
    selected_ids = list(
        dict.fromkeys(
            activity.poi_id for day in draft.days for activity in day.activities
        )
    )
    details = await asyncio.gather(
        *(amap_gateway.get_poi_detail(poi_id) for poi_id in selected_ids)
    )
    return {
        "draft": draft.model_dump(mode="json"),
        "detailed_pois": [item.model_dump(mode="json") for item in details],
    }


async def query_local_routes(state: ChatState) -> dict[str, list[dict[str, Any]]]:
    """Query all adjacent daily routes concurrently."""
    request = TripPlanRequest.model_validate(state["trip_request"])
    draft = TripPlanDraft.model_validate(state["draft"])
    detailed = {
        item.poi_id: item
        for item in [PoiOption.model_validate(value) for value in state["detailed_pois"]]
    }
    mode = (
        "transit"
        if {"地铁", "公交"}.intersection(request.transport_preferences)
        else "walk"
    )
    calls = [
        amap_gateway.query_route(
            detailed[left.poi_id],
            detailed[right.poi_id],
            city=request.destination,
            mode=mode,
        )
        for day in draft.days
        for left, right in zip(day.activities, day.activities[1:], strict=False)
    ]
    try:
        routes = await asyncio.gather(*calls)
    except Exception as exc:
        logger.error("Amap local route query failed: %s", type(exc).__name__)
        raise
    return {"routes": [item.model_dump(mode="json") for item in routes]}


def assemble_plan(state: ChatState) -> dict[str, dict[str, Any]]:
    """Build the authoritative TripPlan and calculate its budget."""
    plan = build_trip_plan(
        TripPlanRequest.model_validate(state["trip_request"]),
        TripPlanDraft.model_validate(state["draft"]),
        GuideSearchResult.model_validate(state["guides"]),
        TrainSearchResult.model_validate(state["trains"]),
        PoiSearchResult.model_validate(state["pois"]),
        HotelSearchResult.model_validate(state["hotels"]),
        WeatherResult.model_validate(state["weather"]),
        [PoiOption.model_validate(value) for value in state["detailed_pois"]],
        [RouteResult.model_validate(value) for value in state["routes"]],
    )
    return {"plan": plan.model_dump(mode="json")}


def validate_plan_node(state: ChatState) -> dict[str, list[str]]:
    """Evaluate deterministic plan invariants."""
    return {"violations": validate_trip_plan(TripPlan.model_validate(state["plan"]))}


def route_after_validation(state: ChatState) -> str:
    """Route clean plans to the critic, and broken plans to revision or failure."""
    if state["violations"]:
        if state.get("revision_count", 0) == 0:
            return "revise_draft"
        return "fail_plan"
    return "review_plan"


async def revise_draft(state: ChatState) -> dict[str, Any]:
    """Ask Qwen to repair deterministic violations or critic suggestions once."""
    review = state.get("review") or {}
    suggestions = review.get("suggestions", [])
    prompt = (
        "请以 JSON 格式输出修订后的结构化旅行草案（顶层直接是以下字段，不要包裹在其他对象中）：\n"
        '{"selected_train_no": "<车次号或null>", "selected_hotel_id": "<酒店poi_id>", '
        '"days": [{"plan_date": "YYYY-MM-DD", "activities": [{"poi_id": "<景点poi_id>", '
        '"start_time": "HH:MM", "end_time": "HH:MM", "notes": "说明"}]}], '
        '"budget_items": [{"category": "hotel|food|ticket|local_transport|train", '
        '"amount": 0, "estimated": true, "description": "说明"}], '
        '"preferences_used": ["偏好"]}\n'
        "修订结构化旅行草案，必须解决全部违反项和评审建议，并继续只引用研究结果中存在的ID。\n"
        f"违反项：{json.dumps(state['violations'], ensure_ascii=False)}\n"
        f"评审建议：{json.dumps(suggestions, ensure_ascii=False)}\n"
        f"原草案：{json.dumps(state['draft'], ensure_ascii=False)}\n"
        f"研究上下文：{_planning_context(state)}"
    )
    try:
        draft = await create_chat_model("qwen").with_structured_output(
            TripPlanDraft, method="json_mode"
        ).ainvoke(prompt)
    except Exception as exc:
        logger.error("Structured draft revision failed: %s", type(exc).__name__)
        raise
    return {"draft": draft.model_dump(mode="json"), "revision_count": 1}


def fail_plan(state: ChatState) -> None:
    """Reject a plan that still violates deterministic constraints."""
    raise ValueError("PLAN_VALIDATION_FAILED: " + "; ".join(state["violations"]))


async def review_plan(state: ChatState) -> dict[str, dict[str, Any]]:
    """Ask the DeepSeek critic for soft warnings after deterministic validation."""
    configurable = ChatConfigurable.from_context()
    if configurable.agent_mode != "multi":
        return {}
    plan = TripPlan.model_validate(state["plan"])
    request = TripPlanRequest.model_validate(state["trip_request"])
    prompt = CRITIC_SYSTEM_PROMPT + "\n\n" + json.dumps(
        {
            "plan": plan.model_dump(mode="json"),
            "request": request.model_dump(mode="json"),
            "memories": state.get("memories", ""),
            "research": _planning_context(state),
        },
        ensure_ascii=False,
    )
    try:
        review = await create_chat_model(
            configurable.critic_provider
        ).with_structured_output(PlanReview).ainvoke(prompt)
    except Exception as exc:
        # Reviewer failure must not block planning: degrade to no review.
        logger.warning(
            "Plan review unavailable; continuing without review: %s",
            type(exc).__name__,
        )
        return {}
    review = _sanitize_review(review)
    return {"review": review.model_dump(mode="json")}


def _sanitize_review(review: PlanReview) -> PlanReview:
    """Distrust reviewer warnings when the review carries no traceable evidence."""
    has_evidence = any(item.ref.strip() for item in review.evidence)
    if not has_evidence:
        return review.model_copy(update={"warnings": []})
    return review.model_copy(update={"warnings": review.warnings[:10]})


def route_after_review(state: ChatState) -> str:
    """Let a severe review trigger one revision; otherwise explain the plan."""
    review = state.get("review")
    if review and review.get("severe") and state.get("revision_count", 0) == 0:
        return "revise_draft"
    return "explain_plan"


async def explain_plan(state: ChatState) -> dict[str, dict[str, Any]]:
    """Generate a human-readable explanation of the validated plan.

    Covers requirement coverage, potential issues, and suggestions grounded in
    the researched guides. Advisory only: a failure must not block rendering.
    """
    try:
        plan = TripPlan.model_validate(state["plan"])
        request = TripPlanRequest.model_validate(state["trip_request"])
        prompt = (
            EXPLAIN_PROMPT
            + "\n\n"
            + json.dumps(
                {
                    "plan": plan.model_dump(mode="json"),
                    "request": request.model_dump(mode="json"),
                    "research": _planning_context(state),
                    "review": state.get("review") or {},
                },
                ensure_ascii=False,
            )
        )
        response = await create_chat_model("qwen").ainvoke(prompt)
        return {"explanation": str(response.content)}
    except Exception as exc:
        # Explanation is advisory: never block rendering on its failure.
        logger.warning(
            "Plan explanation unavailable; rendering plan without explanation: %s",
            type(exc).__name__,
        )
        return {}


def render_markdown(state: ChatState) -> dict[str, Any]:
    """Create both public structured and Markdown views from one plan.

    The rendered plan is appended to the conversation history and the
    ``trip_request`` marker is cleared so follow-up chat turns route to the
    conversation path instead of re-running the planning pipeline.
    """
    plan = TripPlan.model_validate(state["plan"])
    review = state.get("review")
    if review:
        warnings = [PlanWarning.model_validate(item) for item in review.get("warnings", [])]
        plan = merge_plan_warnings(plan, warnings)
    result = TripPlanResult(
        plan=plan,
        markdown=render_trip_plan_markdown(plan),
        explanation=state.get("explanation", ""),
    )
    return {
        "result": result.model_dump(mode="json"),
        "messages": [AIMessage(content=result.markdown)],
        "trip_request": None,
        "last_request": state.get("trip_request"),
    }


async def schedule_memories(state: ChatState) -> None:
    """Schedule background extraction using user messages only."""
    configurable = ChatConfigurable.from_context()
    human_messages = [
        message for message in state["messages"] if isinstance(message, HumanMessage)
    ]
    try:
        await get_client().runs.create(
            thread_id=None,
            after_seconds=configurable.delay_seconds,
            assistant_id=configurable.mem_assistant_id,
            input={"messages": human_messages},
            config={"configurable": {"user_id": configurable.user_id}},
        )
    except Exception as exc:
        logger.warning(
            "Memory extraction scheduling failed: %s", type(exc).__name__
        )


def select_input_path(state: ChatState) -> str:
    """Route typed form requests to planning and all other messages to chat."""
    if state.get("trip_request") is not None:
        return "validate_request"
    return "intent_detect"


async def intent_detect(state: ChatState) -> dict[str, dict[str, Any]]:
    """Turn an explicit plan-update request into a fresh trip_request.

    If the latest user message asks to modify the generated plan, rebuild a
    complete ``TripPlanRequest`` from the last request plus the requested
    changes and re-enter the planning pipeline; otherwise stay in chat.
    """
    try:
        recent = [
            str(message.content)
            for message in state["messages"]
            if isinstance(message, HumanMessage)
        ][-3:]
        prompt = (
            INTENT_PROMPT
            + "\n\n"
            + json.dumps(
                {
                    "last_request": state.get("last_request"),
                    "recent_user_messages": recent,
                },
                ensure_ascii=False,
            )
        )
        intent = await create_chat_model("qwen").with_structured_output(
            IntentResult, method="json_mode"
        ).ainvoke(prompt)
        if intent.should_update and intent.updated_request is not None:
            return {"trip_request": intent.updated_request.model_dump(mode="json")}
        return {}
    except Exception:
        # Intent detection is advisory: fall back to the chat path.
        return {}


def route_after_intent(state: ChatState) -> str:
    """Route detected plan-update requests back into the planning pipeline."""
    if state.get("trip_request") is not None:
        return "validate_request"
    return "bot"


builder = StateGraph(ChatState, config_schema=ChatConfigurable)
builder.add_node("bot", bot)
builder.add_node("tools", ToolNode(TOOLS, handle_tool_errors=True))
builder.add_node("finalize_message", finalize_message)
builder.add_node("intent_detect", intent_detect)
builder.add_node("validate_request", validate_request)
builder.add_node("recall_memories", recall_planning_memories)
builder.add_node("search_guides", research_guides)
builder.add_node("query_trains", research_trains)
builder.add_node("search_pois", research_pois)
builder.add_node("search_hotels", research_hotels)
builder.add_node("query_weather", research_weather)
builder.add_node("generate_draft", generate_draft)
builder.add_node("enrich_selected_pois", enrich_selected_pois)
builder.add_node("query_local_routes", query_local_routes)
builder.add_node("build_trip_plan", assemble_plan)
builder.add_node("validate_plan", validate_plan_node)
builder.add_node("review_plan", review_plan)
builder.add_node("explain_plan", explain_plan)
builder.add_node("revise_draft", revise_draft)
builder.add_node("fail_plan", fail_plan)
builder.add_node("render_markdown", render_markdown)
builder.add_node("schedule_memories", schedule_memories)

builder.add_conditional_edges(
    START,
    select_input_path,
    {"validate_request": "validate_request", "intent_detect": "intent_detect"},
)
builder.add_conditional_edges(
    "intent_detect",
    route_after_intent,
    {"validate_request": "validate_request", "bot": "bot"},
)
builder.add_conditional_edges(
    "bot",
    tools_condition,
    {"tools": "tools", "__end__": "finalize_message"},
)
builder.add_edge("tools", "bot")
builder.add_edge("finalize_message", "schedule_memories")

builder.add_edge("validate_request", "recall_memories")
research_nodes = [
    "search_guides",
    "query_trains",
    "search_pois",
    "search_hotels",
    "query_weather",
]
for node in research_nodes:
    builder.add_edge("recall_memories", node)
builder.add_edge(research_nodes, "generate_draft")
builder.add_edge("generate_draft", "enrich_selected_pois")
builder.add_edge("enrich_selected_pois", "query_local_routes")
builder.add_edge("query_local_routes", "build_trip_plan")
builder.add_edge("build_trip_plan", "validate_plan")
builder.add_conditional_edges(
    "validate_plan",
    route_after_validation,
    {
        "review_plan": "review_plan",
        "revise_draft": "revise_draft",
        "fail_plan": "fail_plan",
    },
)
builder.add_conditional_edges(
    "review_plan",
    route_after_review,
    {
        "revise_draft": "revise_draft",
        "explain_plan": "explain_plan",
    },
)
builder.add_edge("revise_draft", "enrich_selected_pois")
builder.add_edge("explain_plan", "render_markdown")
builder.add_edge("render_markdown", "schedule_memories")
builder.add_edge("schedule_memories", END)

graph = builder.compile()
