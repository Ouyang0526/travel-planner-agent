"""Typed LangGraph SDK calls used by the Flet Web app."""

from typing import Any

from langgraph_sdk import get_client

from travel_domain.models import CHAT_RESULT_ADAPTER, ChatResult, TripPlanRequest


async def run_chat_output(
    client: Any,
    user_id: str,
    thread_id: str,
    message: str,
    trip_request: TripPlanRequest | None = None,
    assistant_id: str = "chatbot",
) -> dict[str, Any]:
    """Run one typed request through the chatbot graph."""
    await client.threads.create(thread_id=thread_id, if_exists="do_nothing")
    graph_input: dict[str, Any] = {"messages": [{"role": "user", "content": message}]}
    if trip_request is not None:
        graph_input["trip_request"] = trip_request.model_dump(mode="json")
    return await client.runs.wait(
        thread_id,
        assistant_id,
        input=graph_input,
        config={"configurable": {"user_id": user_id, "thread_id": thread_id}},
    )


def parse_chat_result(output: dict[str, Any]) -> ChatResult:
    """Validate the public graph result discriminated union."""
    if "result" not in output:
        raise ValueError("运行结果中没有 result")
    return CHAT_RESULT_ADAPTER.validate_python(output["result"])


async def run_chat(
    service_url: str,
    user_id: str,
    thread_id: str,
    message: str,
    trip_request: TripPlanRequest | None = None,
    assistant_id: str = "chatbot",
) -> ChatResult:
    """Send one request and return a validated ChatResult."""
    client = get_client(url=service_url.rstrip("/"))
    output = await run_chat_output(
        client,
        user_id,
        thread_id,
        message,
        trip_request=trip_request,
        assistant_id=assistant_id,
    )
    return parse_chat_result(output)
