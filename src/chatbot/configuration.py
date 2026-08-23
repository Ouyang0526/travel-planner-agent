"""Define runtime configuration for the travel agent."""

import logging
import os
from dataclasses import dataclass, fields

from langchain_openai import ChatOpenAI
from langgraph.config import get_config

from chatbot.prompts import SYSTEM_PROMPT

logger = logging.getLogger("travel_agent.chatbot.configuration")

CHAT_PROVIDERS = {
    "qwen": ("QWEN_CHAT_URL", "QWEN_CHAT_KEY", "QWEN_CHAT_MODEL"),
    "deepseek": (
        "DEEPSEEK_CHAT_URL",
        "DEEPSEEK_CHAT_KEY",
        "DEEPSEEK_CHAT_MODEL",
    ),
}


def create_chat_model(provider: str | None = None) -> ChatOpenAI:
    """Create the configured OpenAI-compatible chat model."""
    provider = provider or os.environ["CHAT_PROVIDER"]
    if provider not in CHAT_PROVIDERS:
        raise ValueError(f"CHAT_PROVIDER 仅支持：{', '.join(CHAT_PROVIDERS)}")
    url_name, key_name, model_name = CHAT_PROVIDERS[provider]
    try:
        model = os.environ[model_name]
        api_key = os.environ[key_name]
        base_url = os.environ[url_name]
        result = ChatOpenAI(
            model=model,
            api_key=api_key,
            base_url=base_url,
            extra_body={"enable_thinking": False},
            max_retries=0,
            temperature=0,
        )
    except Exception:
        logger.error("Chat model initialization failed for provider=%s", provider)
        raise
    return result


@dataclass(kw_only=True)
class ChatConfigurable:
    """Fields accepted by the chatbot graph."""

    user_id: str
    thread_id: str
    mem_assistant_id: str = "memory_graph"
    delay_seconds: int = 3
    system_prompt: str = SYSTEM_PROMPT
    agent_mode: str = "multi"
    critic_provider: str = "deepseek"

    @classmethod
    def from_context(cls) -> "ChatConfigurable":
        """Create configuration from the active LangGraph run."""
        try:
            config = get_config()
            configurable = config.get("configurable", {}) if config else {}
        except RuntimeError:
            configurable = {}

        runtime_fields = {field.name for field in fields(cls) if field.init}
        env_defaults = {
            "agent_mode": os.environ.get("AGENT_MODE", "multi"),
            "critic_provider": os.environ.get("CRITIC_PROVIDER", "deepseek"),
        }
        values = {
            key: value
            for key, value in configurable.items()
            if key in runtime_fields
        }
        for key, value in env_defaults.items():
            values.setdefault(key, value)
        return cls(**values)
