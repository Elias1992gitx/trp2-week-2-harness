"""Relay front door tests with a fake relay session: no network, no key, no health checks used.

Run: uv run pytest
"""

import re
from types import SimpleNamespace

import anyio
import pytest

from harness.frontdoor import relay

pytestmark = pytest.mark.anyio

# Patterns from the relay's own endpoint_reply schema (docs/relay-tools.md).
MESSAGE_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")
ERROR_CODE = re.compile(r"^[a-z][a-z0-9_.]{0,63}$")


class FakeRelay:
    """Records relay calls; can add latency or fail ack / the first reply."""

    def __init__(self, delay=0.0, fail_ack=False, fail_reply_once=False):
        self.calls = []
        self.delay = delay
        self.fail_ack = fail_ack
        self.fail_reply_once = fail_reply_once

    async def call_tool(self, name, args, **kwargs):
        self.calls.append((name, args))
        await anyio.sleep(self.delay)
        if name == "endpoint_inbox_ack" and self.fail_ack:
            raise RuntimeError("ack down")
        if name == "endpoint_reply" and self.fail_reply_once:
            self.fail_reply_once = False
            raise RuntimeError("reply down")
        return SimpleNamespace(
            is_error=False, structured_content={"status": "accepted"}, content=[]
        )

    def names(self):
        return [name for name, _ in self.calls]

    def last_reply(self):
        return [args for name, args in self.calls if name == "endpoint_reply"][-1]


def assert_valid_reply(reply):
    """Matches the endpoint_reply input schema: message_id plus output XOR error."""
    assert set(reply) <= {"message_id", "output", "error"}
    assert MESSAGE_ID.match(reply["message_id"])
    assert ("output" in reply) != ("error" in reply)
    if "output" in reply:
        assert isinstance(reply["output"], dict)
    else:
        assert ERROR_CODE.match(reply["error"]["code"])
        assert len(reply["error"].get("message", "")) <= 500


async def test_health_answers_describe_per_contract():
    fake = FakeRelay()
    await relay._handle_item(
        fake, {"message_id": "m1", "run_id": "r", "kind": "health", "tool": "describe", "args": {}}
    )
    reply = fake.last_reply()
    assert_valid_reply(reply)
    assert reply["output"]["contract_version"] == "1"  # a string, per Factory contract v1
    assert reply["output"]["name"] and reply["output"]["version"]


async def test_health_without_tool_defaults_to_describe():
    fake = FakeRelay()
    await relay._handle_item(fake, {"message_id": "m2", "kind": "health"})
    assert fake.last_reply()["output"]["contract_version"] == "1"


async def test_health_skips_ack_so_it_takes_one_round_trip():
    fake = FakeRelay(delay=1.0)
    start = anyio.current_time()
    await relay._handle_item(fake, {"message_id": "m3", "kind": "health", "tool": "describe"})
    assert fake.names() == ["endpoint_reply"]
    assert anyio.current_time() - start < 1.5


async def test_slow_tools_ack_in_parallel_with_the_work():
    fake = FakeRelay(delay=1.0)
    start = anyio.current_time()
    await relay._handle_item(fake, {"message_id": "m4", "kind": "call", "tool": "deliver"})
    assert sorted(fake.names()) == ["endpoint_inbox_ack", "endpoint_reply"]
    assert anyio.current_time() - start < 1.5


async def test_unknown_tool_returns_a_valid_error():
    fake = FakeRelay()
    await relay._handle_item(fake, {"message_id": "m5", "kind": "call", "tool": "nope", "args": {}})
    reply = fake.last_reply()
    assert_valid_reply(reply)
    assert reply["error"]["code"] == "unknown_tool"


async def test_webhook_is_answered_with_empty_object():
    fake = FakeRelay()
    await relay._handle_item(
        fake,
        {"message_id": "m6", "kind": "webhook", "type": "approval.decided", "webhook_id": "w", "body": {}},
    )
    assert fake.last_reply() == {"message_id": "m6", "output": {}}


async def test_repeated_webhook_id_is_recorded_once():
    from harness.traffic import idempotency

    fake = FakeRelay()
    first = {"message_id": "a1", "kind": "webhook", "type": "t", "webhook_id": "wh1", "body": {"n": 1}}
    again = {"message_id": "a2", "kind": "webhook", "type": "t", "webhook_id": "wh1", "body": {"n": 2}}
    await relay._handle_item(fake, first)
    await relay._handle_item(fake, again)
    assert fake.last_reply() == {"message_id": "a2", "output": {}}
    assert idempotency.store().get("webhooks", "wh1")["body"] == {"n": 1}


async def test_failed_ack_still_replies():
    fake = FakeRelay(fail_ack=True)
    await relay._handle_item(fake, {"message_id": "m7", "kind": "call", "tool": "deliver"})
    assert "endpoint_reply" in fake.names()


async def test_failed_reply_is_retried_once():
    fake = FakeRelay(fail_reply_once=True)
    await relay._handle_item(fake, {"message_id": "m8", "kind": "health", "tool": "describe"})
    assert fake.names().count("endpoint_reply") == 2
    assert_valid_reply(fake.last_reply())


async def test_a_broken_item_never_raises():
    fake = FakeRelay()
    await relay._handle_item(fake, {"kind": "call"})  # no message_id: must not crash the loop


async def test_one_failed_poll_does_not_drop_the_connection():
    class FlakyPolls(FakeRelay):
        async def call_tool(self, name, args, **kwargs):
            self.calls.append((name, args))
            polls = self.names().count("endpoint_inbox_next")
            if name == "endpoint_inbox_next" and polls == 1:
                raise RuntimeError("timed out")
            if name == "endpoint_inbox_next" and polls == 2:
                item = {"message_id": "p1", "kind": "health", "tool": "describe"}
                return SimpleNamespace(is_error=False, structured_content={"item": item}, content=[])
            if name == "endpoint_inbox_next":
                await anyio.sleep(10)
            return SimpleNamespace(is_error=False, structured_content={"status": "accepted"}, content=[])

    fake = FlakyPolls()
    with anyio.move_on_after(2.5):
        async with anyio.create_task_group() as tg:
            tg.start_soon(relay._poll, fake, tg)
    assert "endpoint_reply" in fake.names()  # the poller survived the failure and kept serving


async def test_too_many_polls_waits_instead_of_reconnecting(monkeypatch):
    monkeypatch.setattr(relay, "POLL_WAIT_S", 0.1)

    class Busy(FakeRelay):
        async def call_tool(self, name, args, **kwargs):
            self.calls.append((name, args))
            if name == "endpoint_inbox_next" and self.names().count("endpoint_inbox_next") <= 6:
                text = '{"error": {"code": "relay_too_many_polls"}}'
                return SimpleNamespace(is_error=True, structured_content=None, content=[SimpleNamespace(text=text)])
            await anyio.sleep(10)

    fake = Busy()
    with anyio.move_on_after(1.5):
        async with anyio.create_task_group() as tg:
            tg.start_soon(relay._poll, fake, tg)  # would raise after 5 counted failures
    assert fake.names().count("endpoint_inbox_next") >= 7
