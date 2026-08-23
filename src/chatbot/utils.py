"""Define utility functions for your graph."""

import json


def format_memories(memories: list[dict] | None) -> str:
    """Format the user's memories retrieved from the persistent vector store."""
    if not memories:
        return ""
    formatted = "\n".join(
        f"{item.get('memory_type', 'Memory')}: "
        f"{json.dumps(item.get('content') or {}, ensure_ascii=False)}"
        for item in memories
    )
    return f"""

## Memories

You have noted the following memorable events from previous interactions with the user.
<memories>
{formatted}
</memories>
"""
