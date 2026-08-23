"""Fixed memory schemas and runtime configuration for the travel agent."""

import os
from dataclasses import dataclass, fields
from typing import Literal

from langchain_openai import OpenAIEmbeddings
from langgraph.config import get_config
from pydantic import BaseModel, Field


class TravelProfile(BaseModel):
    """Current travel preferences that should be updated in place."""

    budget: str | None = Field(default=None, description="单人旅行预算及口径")
    travel_pace: str | None = Field(default=None, description="偏好的旅行节奏")
    transport_preferences: list[str] = Field(
        default_factory=list, description="交通工具和出行方式偏好"
    )
    accommodation_preferences: list[str] = Field(
        default_factory=list, description="住宿类型、位置和设施偏好"
    )
    food_preferences: list[str] = Field(
        default_factory=list, description="喜欢或需要的饮食偏好"
    )
    avoidances: list[str] = Field(
        default_factory=list, description="应避免的食物、场所或行程特征"
    )


class TripMemory(BaseModel):
    """Feedback from one completed trip that may improve future plans."""

    destination: str = Field(description="已完成旅行的目的地")
    trip_type: str | None = Field(default=None, description="旅行类型或同行人")
    liked: list[str] = Field(default_factory=list, description="用户喜欢的经历")
    disliked: list[str] = Field(default_factory=list, description="用户不满意的经历")
    feedback: str = Field(description="对未来旅行规划有用的总结")


@dataclass(frozen=True)
class MemoryConfig:
    """One fixed memory type managed by LangMem."""

    name: str
    schema: type[BaseModel]
    update_mode: Literal["patch", "insert"]
    instructions: str


@dataclass(kw_only=True)
class Configuration:
    """Fields accepted by the background memory graph."""

    user_id: str
    max_extraction_steps: int = 1

    @classmethod
    def from_context(cls) -> "Configuration":
        """Create configuration from the active LangGraph run."""
        try:
            config = get_config()
            configurable = config.get("configurable", {}) if config else {}
        except RuntimeError:
            configurable = {}

        runtime_fields = {field.name for field in fields(cls) if field.init}
        return cls(
            **{
                key: value
                for key, value in configurable.items()
                if key in runtime_fields
            }
        )


DEFAULT_MEMORY_CONFIGS = (
    MemoryConfig(
        name="TravelProfile",
        schema=TravelProfile,
        update_mode="patch",
        instructions=(
            "只提取用户明确表达的当前旅行偏好。"
            "新偏好与旧值冲突时更新旧值，保留未被否定的其他字段。"
        ),
    ),
    MemoryConfig(
        name="TripMemory",
        schema=TripMemory,
        update_mode="insert",
        instructions=(
            "仅当用户明确描述过往已完成的旅行经历时创建 TripMemory。"
            "没有明确经历时不得调用 TripMemory，不得写入 N/A、未知、无记录、"
            "无法提取或其他说明性占位内容。"
            "不将未来计划、攻略内容、车次数据或助手建议写入记忆。"
        ),
    ),
)


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed Store documents with the configured compatible endpoint."""
    embeddings = OpenAIEmbeddings(
        model=os.environ["EMBEDDING_MODEL"],
        dimensions=1024,
        api_key=os.environ["EMBEDDING_KEY"],
        base_url=os.environ["EMBEDDING_URL"],
        check_embedding_ctx_length=False,
        max_retries=0,
    )
    return await embeddings.aembed_documents(texts)
