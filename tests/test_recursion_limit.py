"""AGENT_RECURSION_LIMIT bounds one agent turn, and a turn that hits it still gets a reply (#79).

The models here are fakes: one that keeps asking for a tool and never answers, and
one that uses a set number of tool rounds and then answers. No network or API key.
"""

from __future__ import annotations

import itertools

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import agents.graph as graph
import agents.sub_agents as sub_agents
from config import MIN_AGENT_RECURSION_LIMIT, _recursion_limit_from_env, config
from core.run import STEP_LIMIT_REPLY, run_agent

# create_react_agent's own reply when it runs out of steps before the limit is hit.
NEED_MORE_STEPS = "Sorry, need more steps to process this request."


class _FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def _complaints_model(calls: list[int], tool_rounds: int | None) -> _FakeToolModel:
    """Calls get_complaint_stats `tool_rounds` times, then answers; None never answers."""

    def responses():
        for n in itertools.count(1):
            calls.append(n)
            if tool_rounds is None or n <= tool_rounds:
                call = {"name": "get_complaint_stats", "args": {}, "id": f"call_{n}", "type": "tool_call"}
                yield AIMessage(content="", tool_calls=[call])
            else:
                yield AIMessage(content=f"Answered after {tool_rounds} tool calls.")

    return _FakeToolModel(messages=responses())


def _clear_agent_caches() -> None:
    for factory in (graph._get_complaints_agent, graph._get_posting_agent, graph._get_funnel_agent):
        factory.cache_clear()


@pytest.fixture
def complaints_agent(monkeypatch):
    """Route every message to the complaints agent and give it a fake model.

    Returns the list that records each complaints-model call. The agent factories are
    cached, so they are cleared before and after the test.
    """
    calls: list[int] = []

    def use(tool_rounds: int | None, limit: int) -> list[int]:
        router = GenericFakeChatModel(messages=iter([AIMessage(content="complaint")]))
        model = _complaints_model(calls, tool_rounds)
        monkeypatch.setattr(graph, "ChatOpenAI", lambda *a, **k: router)
        monkeypatch.setattr(sub_agents, "_make_llm", lambda *a, **k: model)
        monkeypatch.setattr(config, "AGENT_RECURSION_LIMIT", limit)
        return calls

    _clear_agent_caches()
    yield use
    _clear_agent_caches()


# Odd and even limits end differently (create_react_agent's own check fires first on
# even ones), the minimum, and the default. Both endings are a normal reply.
LIMITS = [MIN_AGENT_RECURSION_LIMIT, 4, 25, 26]


@pytest.mark.parametrize("limit", LIMITS)
def test_a_model_stuck_calling_tools_ends_with_a_reply(complaints_agent, limit):
    calls = complaints_agent(tool_rounds=None, limit=limit)
    result = run_agent("Show me complaint stats")
    assert result.reply in (STEP_LIMIT_REPLY, NEED_MORE_STEPS)
    # For this graph (router, then the complaints agent), the model is called
    # (limit + 1) // 2 times: a graph-step limit, not an exact budget of model calls.
    assert len(calls) == (limit + 1) // 2


def test_a_turn_that_hits_the_limit_keeps_no_partial_state(complaints_agent):
    complaints_agent(tool_rounds=None, limit=25)
    history = [HumanMessage(content="Hi"), AIMessage(content="Hello!")]
    result = run_agent("Show me complaint stats", history=history)
    assert result.reply == STEP_LIMIT_REPLY
    # The graph raised before returning state: no routed intent, and none of this
    # turn's tool-call messages, so the history stays valid for the next turn.
    assert result.intent == "unknown"
    assert [type(m) for m in result.messages] == [HumanMessage, AIMessage, HumanMessage, AIMessage]
    assert result.messages[:2] == history
    assert result.messages[2].content == "Show me complaint stats"
    assert result.messages[3].content == STEP_LIMIT_REPLY
    assert not any(isinstance(m, ToolMessage) for m in result.messages)


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("extra_rounds", [0, 1], ids=["fits", "one-too-many"])
def test_tool_rounds_up_to_the_limit_still_answer(complaints_agent, limit, extra_rounds):
    """Control for the limit: the most tool rounds the limit allows still get the
    model's own answer; one more round gets the step-limit reply instead."""
    most_rounds = (limit - 2) // 2
    rounds = most_rounds + extra_rounds
    complaints_agent(tool_rounds=rounds, limit=limit)
    result = run_agent("Show me complaint stats")
    if extra_rounds == 0:
        assert result.reply == f"Answered after {rounds} tool calls."
        assert result.intent == "complaint"
    else:
        assert result.reply in (STEP_LIMIT_REPLY, NEED_MORE_STEPS)


def test_run_agent_passes_the_limit_to_the_graph(monkeypatch):
    seen = {}

    class RecordingGraph:
        def invoke(self, state, config=None):
            seen.update(config or {})
            return {"messages": [*state["messages"], AIMessage(content="ok")], "intent": "posting"}

    monkeypatch.setattr("core.run.get_marketing_graph", lambda: RecordingGraph())
    monkeypatch.setattr(config, "AGENT_RECURSION_LIMIT", 17)
    run_agent("Write a post")
    assert seen == {"recursion_limit": 17}


def test_only_the_recursion_limit_error_is_turned_into_a_reply(monkeypatch):
    class BrokenGraph:
        def invoke(self, state, config=None):
            raise KeyError("a bug, not a limit")

    monkeypatch.setattr("core.run.get_marketing_graph", lambda: BrokenGraph())
    with pytest.raises(KeyError):
        run_agent("Write a post")


def test_chat_endpoint_returns_the_reply_when_the_limit_is_hit(complaints_agent):
    complaints_agent(tool_rounds=None, limit=25)
    from api.app import app

    response = TestClient(app).post("/chat", json={"message": "Show me complaint stats"})
    assert response.status_code == 200
    assert response.json()["reply"] == STEP_LIMIT_REPLY


def test_recursion_limit_defaults_to_25(monkeypatch):
    monkeypatch.delenv("AGENT_RECURSION_LIMIT", raising=False)
    assert _recursion_limit_from_env() == 25
    monkeypatch.setenv("AGENT_RECURSION_LIMIT", "  ")  # an empty line in .env
    assert _recursion_limit_from_env() == 25


@pytest.mark.parametrize("value", ["3", " 40 "])
def test_recursion_limit_reads_the_environment(monkeypatch, value):
    monkeypatch.setenv("AGENT_RECURSION_LIMIT", value)
    assert _recursion_limit_from_env() == int(value)


@pytest.mark.parametrize("value", ["2", "0", "-5", "abc", "2.5"])
def test_invalid_recursion_limits_are_rejected(monkeypatch, value):
    monkeypatch.setenv("AGENT_RECURSION_LIMIT", value)
    with pytest.raises(ValueError, match="AGENT_RECURSION_LIMIT"):
        _recursion_limit_from_env()
