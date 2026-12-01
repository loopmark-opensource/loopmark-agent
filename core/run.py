"""
Shared programmatic entry point for the marketing graph.

Used by the CLI (`main.py`) and future hosted API backends.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.errors import GraphRecursionError

from agents.graph import get_marketing_graph
from config import config

#: Reply when a turn hits AGENT_RECURSION_LIMIT before the agent answers.
STEP_LIMIT_REPLY = (
    "I couldn't finish this request within the allowed number of steps. "
    "Some actions may already have completed; check their status before retrying."
)


@dataclass
class AgentResult:
    """Structured response from a single agent turn."""

    reply: str
    intent: str
    messages: list[BaseMessage]


def run_agent(
    message: str,
    history: Sequence[BaseMessage] | None = None,
    *,
    model: str | None = None,
) -> AgentResult:
    """
    Run one turn of the marketing agent graph.

    Args:
        message: User input text.
        history: Optional prior conversation messages for multi-turn chat.
        model: Optional OpenAI model override for this turn only (e.g. gpt-4o-mini).

    Returns:
        AgentResult with reply text, routed intent, and full message history.
    """
    selected_model = model or config.OPENAI_MODEL
    graph = get_marketing_graph()
    conversation: list[BaseMessage] = list(history or [])
    conversation.append(HumanMessage(content=message.strip()))

    try:
        result = graph.invoke(
            {"messages": conversation, "model": selected_model},
            config={"recursion_limit": config.AGENT_RECURSION_LIMIT},
        )
    except GraphRecursionError:
        # The graph raised before returning any state, so nothing it produced this
        # turn is kept: no routed intent ("unknown") and no partial tool-call
        # messages, which would leave the history unusable for the next turn.
        # Tools that already ran (a logged complaint, a post) are not undone,
        # which is why the reply asks to check before retrying.
        reply_message = AIMessage(content=STEP_LIMIT_REPLY)
        return AgentResult(
            reply=STEP_LIMIT_REPLY,
            intent="unknown",
            messages=[*conversation, reply_message],
        )
    updated_messages: list[BaseMessage] = result["messages"]
    intent = result.get("intent", "unknown")

    ai_messages = [m for m in updated_messages if isinstance(m, AIMessage)]
    reply = ai_messages[-1].content if ai_messages else ""

    return AgentResult(reply=reply, intent=intent, messages=updated_messages)
