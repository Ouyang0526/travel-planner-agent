"""Background graph that extracts travel memories into persistent Chroma.

Completely decoupled from the in-memory LangGraph Store: extracted memories
are embedded with the configured Qwen endpoint and upserted into the local
Chroma collection (``memory_graph.vector_store``), which persists to
``.memories/``. TravelProfile is patched in place (same stable id), TripMemory
is inserted as new items.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re

from langchain_core.messages import AnyMessage, HumanMessage, convert_to_messages
from langgraph.func import entrypoint, task
from langgraph.graph import add_messages
from typing_extensions import Annotated, TypedDict

from chatbot.configuration import create_chat_model
from memory_graph import configuration, vector_store
from memory_graph.configuration import TravelProfile, TripMemory

logger = logging.getLogger("travel_agent.memory_graph")

PROFILE_EXTRACT_PROMPT = """\
根据用户的对话，提取其当前旅行偏好（TravelProfile JSON）。

旧偏好（可能为空）：{old_profile}

规则：
1. 只提取用户明确表达的偏好；没有提到的字段保持旧值或为空。
2. 用户新偏好与旧值冲突时，用新值覆盖；未被否定的旧字段必须保留。
3. 以 JSON 格式输出，顶层直接是字段，不要包裹在其他对象中：
{{"budget": "...", "travel_pace": "...", "transport_preferences": [...],
"accommodation_preferences": [...], "food_preferences": [...], "avoidances": [...]}}

对话消息：
{messages}
"""

TRIP_EXTRACT_PROMPT = """\
根据用户对话，提取其明确描述的一次已完成旅行的反馈（TripMemory JSON）。

规则：
1. 仅当用户明确描述过往已完成的旅行经历时输出；否则 destination 输出空字符串。
2. 不将未来计划、攻略内容、车次数据或助手建议写入记忆。
3. 以 JSON 格式输出，顶层直接是字段，不要包裹在其他对象中：
{{"destination": "...", "trip_type": "...", "liked": [...], "disliked": [...], "feedback": "..."}}

对话消息：
{messages}
"""

# ponytail: Chinese v1 markers; use a classifier only if measured feedback recall misses.
COMPLETED_TRIP_PATTERN = re.compile(
    r"(?:旅行|旅游).{0,12}(?:已经|已|刚刚)?(?:结束|完成|回来)"
    r"|(?:刚从).{0,12}(?:回来|返回)"
    r"|(?:上次|上周|上个月|去年|曾经).{0,16}(?:去了|去过|去完|到过|旅行|旅游)"
)
_PLACEHOLDER_PATTERN = re.compile(
    r"^(无|没有|未知|暂无|不适用|N/?A|not provided|none|)$", re.IGNORECASE
)


def has_completed_trip(messages: list[AnyMessage]) -> bool:
    """Return whether the user explicitly described a completed trip."""
    return any(
        isinstance(message, HumanMessage)
        and COMPLETED_TRIP_PATTERN.search(str(message.content))
        for message in convert_to_messages(messages)
    )


def _is_placeholder(value: str | None) -> bool:
    return value is None or bool(_PLACEHOLDER_PATTERN.match(value.strip()))


def _profile_text(profile: TravelProfile) -> str:
    parts = [
        f"预算：{profile.budget}",
        f"节奏：{profile.travel_pace}",
        f"交通：{'、'.join(profile.transport_preferences)}",
        f"住宿：{'、'.join(profile.accommodation_preferences)}",
        f"饮食：{'、'.join(profile.food_preferences)}",
        f"避雷：{'、'.join(profile.avoidances)}",
    ]
    return "旅行偏好｜" + "；".join(part for part in parts if not part.endswith("："))


def _trip_text(memory: TripMemory) -> str:
    return (
        f"旅行经历｜目的地：{memory.destination}；"
        f"类型：{memory.trip_type or '未知'}；"
        f"喜欢：{'、'.join(memory.liked)}；"
        f"不喜欢：{'、'.join(memory.disliked)}；"
        f"总结：{memory.feedback}"
    )


class State(TypedDict):
    """Messages supplied by the chatbot graph."""

    messages: Annotated[list[AnyMessage], add_messages]


class ProcessorState(State):
    """Messages plus the memory type currently being processed."""

    function_name: str


async def _extract_profile(user_id: str, messages_text: str) -> None:
    """Patch the user's travel profile in Chroma (stable id, in-place)."""
    existing = [
        item
        for item in vector_store.list_memories(user_id)
        if item["memory_type"] == "TravelProfile"
    ]
    old_profile = existing[0]["content"] if existing else {}
    prompt = PROFILE_EXTRACT_PROMPT.format(
        old_profile=json.dumps(old_profile, ensure_ascii=False),
        messages=messages_text,
    )
    profile = await create_chat_model("qwen").with_structured_output(
        TravelProfile, method="json_mode"
    ).ainvoke(prompt)
    await vector_store.upsert_memory(
        user_id,
        "TravelProfile",
        _profile_text(profile),
        profile.model_dump(mode="json"),
        patch=True,
    )


async def _extract_trip(user_id: str, messages_text: str) -> None:
    """Insert one completed-trip memory; skip when nothing explicit was said."""
    prompt = TRIP_EXTRACT_PROMPT.format(messages=messages_text)
    memory = await create_chat_model("qwen").with_structured_output(
        TripMemory, method="json_mode"
    ).ainvoke(prompt)
    if _is_placeholder(memory.destination):
        return
    await vector_store.upsert_memory(
        user_id,
        "TripMemory",
        _trip_text(memory),
        memory.model_dump(mode="json"),
    )


@task()
async def process_memory_type(state: ProcessorState) -> None:
    """Extract and persist one memory type."""
    configurable = configuration.Configuration.from_context()
    messages_text = "\n".join(
        str(message.content)
        for message in convert_to_messages(state["messages"])
        if isinstance(message, HumanMessage)
    )
    try:
        if state["function_name"] == "TravelProfile":
            await _extract_profile(configurable.user_id, messages_text)
        else:
            await _extract_trip(configurable.user_id, messages_text)
    except Exception as exc:
        logger.error(
            "Memory extraction failed for schema=%s: %s",
            state["function_name"],
            type(exc).__name__,
        )
        raise


@entrypoint(config_schema=configuration.Configuration)
async def graph(state: State) -> None:
    """Extract profile and trip memories in parallel into Chroma."""
    if not state["messages"]:
        raise ValueError("No messages provided")
    tasks: list[ProcessorState] = [
        ProcessorState(messages=state["messages"], function_name="TravelProfile")
    ]
    if has_completed_trip(state["messages"]):
        tasks.append(
            ProcessorState(messages=state["messages"], function_name="TripMemory")
        )
    await asyncio.gather(*[process_memory_type(item) for item in tasks])


__all__ = ["graph"]
