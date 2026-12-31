"""`connect` in Codex: the server asks with a form, and only a typed yes counts.

Codex may accept a form or a tool call by itself, depending on its settings, but it cannot fill in a field.
"""

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest
from mcp import Client
from mcp.server import request_state
from mcp.types import ElicitResult, Implementation

from ps5_remoteplay_mcp.client import DaemonClient
from ps5_remoteplay_mcp.mcp_server import build_server

from .conftest import wait_until
from .test_handover import _text, running

COMMAND = "uvx ps5-remoteplay-mcp resume"
CODEX = ("codex-mcp-client", "0.180.0-alpha.5.1")


def filled(answer) -> ElicitResult:
    return ElicitResult(action="accept", content={"answer": answer})


class Person:
    """Whoever answers the forms, and what they were shown."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.forms = []

    async def __call__(self, context, params):
        self.forms.append(params)
        answer = self.answers.pop(0)
        return await answer() if callable(answer) else answer


@pytest.fixture(params=["2026-07-28", "legacy"])
def mode(request):
    """Codex 0.180.0 speaks the newer protocol: the question travels in an answer, not during the call."""
    return request.param


@asynccontextmanager
async def agent_in(cfg, person, client=CODEX, mode="auto"):
    dc = DaemonClient(cfg, autostart=False)
    info = Implementation(name=client[0], version=client[1])
    try:
        async with Client(
            build_server(cfg, dc), client_info=info, elicitation_callback=person, mode=mode
        ) as c:
            yield c
    finally:
        await dc.aclose()


@pytest.mark.parametrize("read_only", [False, True])
async def test_each_session_takes_its_own_yes(cfg, fake, read_only, mode):
    cfg = replace(cfg, read_only=read_only)
    person = Person(filled("yes"), filled("no"), filled("yes"))
    async with running(cfg, fake, connect=False) as d, agent_in(cfg, person, mode=mode) as agent:
        assert "`connect`" in _text(await agent.call_tool("snapshot", {})) and fake.connects == 0
        assert not (await agent.call_tool("connect", {})).is_error
        assert fake.connects == 1 and not (await agent.call_tool("snapshot", {})).is_error
        fake.take_over()
        await wait_until(lambda: d.state == "handed_over")
        for tool in ("status", "wait_ready", "snapshot"):
            await agent.call_tool(tool, {})
        assert len(person.forms) == 1  # only `connect` asks
        assert (await agent.call_tool("connect", {})).is_error and fake.connects == 1
        assert not (await agent.call_tool("connect", {})).is_error and fake.connects == 2
        assert len(person.forms) == 3


async def test_what_the_person_is_shown(cfg, fake, mode):
    person = Person(filled("no"))
    async with running(cfg, fake, connect=False), agent_in(cfg, person, mode=mode) as agent:
        result = await agent.call_tool("connect", {})
    form = person.forms[0]
    assert "disconnects the PS5's own controller" in form.message and "one session" in form.message
    schema = form.requested_schema
    # required, or an empty form could be accepted without a person
    assert schema["required"] == ["answer"] and list(schema["properties"]) == ["answer"]
    # typed, not picked: in a list Codex takes letters and digits as keys, and "no thanks" picked Yes
    assert schema["properties"]["answer"] == {"type": "string", "title": "Type yes to connect"}
    assert "not_sent" in _text(result) and "did not answer yes" in _text(result)


@pytest.mark.parametrize("answer", ["yes", "Yes", " YES "])
async def test_a_typed_yes(cfg, fake, mode, answer):
    async with running(cfg, fake, connect=False), agent_in(cfg, Person(filled(answer)), mode=mode) as agent:
        assert not (await agent.call_tool("connect", {})).is_error and fake.connects == 1


@pytest.mark.parametrize("answer", ["no", "no thanks", "just do it", "yes, but later", "y", "2", " "])
async def test_other_words_open_nothing(cfg, fake, mode, answer):
    async with running(cfg, fake, connect=False), agent_in(cfg, Person(filled(answer)), mode=mode) as agent:
        result = await agent.call_tool("connect", {})
        assert result.is_error and "did not answer yes" in _text(result) and fake.connects == 0


async def test_a_late_yes_still_counts(cfg, fake, monkeypatch):
    async def after_an_hour():
        now = time.time()
        monkeypatch.setattr(request_state.time, "time", lambda: now + 3600)
        return filled("yes")

    async with running(cfg, fake, connect=False), agent_in(cfg, Person(after_an_hour), mode="auto") as agent:
        result = await agent.call_tool("connect", {})
    assert not result.is_error and fake.connects == 1


@pytest.mark.parametrize(
    "answer",
    [
        ElicitResult(action="decline"),  # Codex by itself under approval_policy=never, Full Access included
        ElicitResult(action="cancel"),  # Esc, or `codex exec`
        ElicitResult(action="accept", content={}),  # what Codex fills in when it accepts by itself
        ElicitResult(action="accept"),
        ElicitResult(action="decline", content={"answer": "yes"}),
        filled(True),
        filled(["yes"]),
    ],
)
async def test_an_answer_no_person_typed_opens_nothing(cfg, fake, answer, mode):
    async with running(cfg, fake, connect=False) as d, agent_in(cfg, Person(answer), mode=mode) as agent:
        result = await agent.call_tool("connect", {})
        text = _text(result)
        assert result.is_error and "not_sent" in text
        assert COMMAND in text and "Never run that command yourself" in text  # the way when nobody was asked
        d.kick()
        await asyncio.sleep(1.6)
        assert fake.connects == 0 and d._permitted_until == 0


@pytest.mark.parametrize(
    ("client", "mode", "can_ask"),
    [
        (("codex-mcp-client", "0.179.9"), "auto", True),  # not checked
        (("codex-mcp-client", "dev"), "auto", True),
        (("some client", "9.9.9"), "auto", True),  # may answer forms by itself
        (("some client", "9.9.9"), "legacy", True),
        (CODEX, "auto", False),
        (CODEX, "legacy", False),
    ],
)
async def test_where_a_form_is_no_proof_the_terminal_stays(cfg, fake, client, mode, can_ask):
    person = Person(filled("yes"))
    async with (
        running(cfg, fake, connect=False),
        agent_in(cfg, person if can_ask else None, client, mode) as agent,
    ):
        for tool in ("connect", "snapshot", "status"):
            text = _text(await agent.call_tool(tool, {}))
            assert COMMAND in text and "call `connect`" not in text, tool
        assert fake.connects == 0 and person.forms == []


async def test_claude_code_asks_once_and_gets_no_form(cfg, fake):
    person = Person()
    async with (
        running(cfg, fake, connect=False),
        agent_in(cfg, person, ("claude-code", "2.1.358")) as agent,
    ):
        assert not (await agent.call_tool("connect", {})).is_error
        assert fake.connects == 1 and person.forms == []


async def test_no_permission_exists_while_the_question_is_open(cfg, fake, mode):
    asked, answered = asyncio.Event(), asyncio.Event()

    async def slowly():
        asked.set()
        await answered.wait()
        return filled("yes")

    async with (
        running(cfg, fake, connect=False) as d,
        agent_in(cfg, Person(slowly, slowly), mode=mode) as agent,
    ):
        call = asyncio.create_task(agent.call_tool("connect", {}))
        await asked.wait()
        d.kick()
        await asyncio.sleep(1.6)
        assert fake.connects == 0 and d._permitted_until == 0
        call.cancel()  # the turn was interrupted; a late yes must not connect
        await asyncio.gather(call, return_exceptions=True)
        answered.set()
        await asyncio.sleep(0.5)
        assert fake.connects == 0
        assert not (await agent.call_tool("connect", {})).is_error  # a new question
        assert fake.connects == 1


async def test_a_repeated_answer_opens_no_second_session(cfg, fake):
    async with running(cfg, fake, connect=False) as d, agent_in(cfg, Person()) as agent:
        send = agent.session.call_tool
        question = await send("connect", {}, allow_input_required=True)
        answer = {"input_responses": {"connect": filled("yes")}, "request_state": question.request_state}
        assert not (await send("connect", {}, **answer)).is_error and fake.connects == 1
        fake.take_over()
        await wait_until(lambda: d.state == "handed_over")
        again = await send("connect", {}, **answer)
        assert again.is_error and "not_sent" in _text(again) and fake.connects == 1
        # an answer to a question that was never put is only a reason to ask
        unasked = await send(
            "connect", {}, input_responses=answer["input_responses"], allow_input_required=True
        )
        assert unasked.input_requests and fake.connects == 1
