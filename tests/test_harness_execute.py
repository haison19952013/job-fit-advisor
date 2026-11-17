"""Step 6 helpers: timeout, retry with backoff, idempotency."""

import asyncio

import pytest

from src.backend.harness.execute import (
    IdempotencyStore,
    RetryableError,
    ToolExecutionError,
    run_with_policy,
)


async def no_sleep(_):  # keeps the tests instant; sleeps are recorded by the tests that care
    return None


def test_success_passes_through_for_sync_and_async_functions():
    async def a(x):
        return x + 1

    assert asyncio.run(run_with_policy(a, 1)) == 2
    assert asyncio.run(run_with_policy(lambda x: x * 2, 4)) == 8


def test_timeout_raises_tool_execution_error():
    async def slow():
        await asyncio.sleep(5)

    with pytest.raises(ToolExecutionError) as e:
        asyncio.run(run_with_policy(slow, timeout_s=0.05, retries=1, sleep=no_sleep))
    assert e.value.code == "timeout"


def test_retries_transient_errors_with_exponential_backoff_then_succeeds():
    calls, sleeps = [], []

    async def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise RetryableError("try again")
        return "ok"

    async def record(s):
        sleeps.append(s)

    assert asyncio.run(run_with_policy(flaky, retries=3, backoff_s=0.1, sleep=record)) == "ok"
    assert len(calls) == 3 and sleeps == [0.1, 0.2]


def test_gives_up_after_retries_are_exhausted():
    async def always():
        raise ConnectionError("down")

    with pytest.raises(ToolExecutionError) as e:
        asyncio.run(run_with_policy(always, retries=2, sleep=no_sleep))
    assert e.value.code == "retries_exhausted"


def test_non_transient_errors_are_not_retried():
    calls = []

    async def bug():
        calls.append(1)
        raise ValueError("a real bug")

    with pytest.raises(ValueError):
        asyncio.run(run_with_policy(bug, retries=3, sleep=no_sleep))
    assert len(calls) == 1


def test_idempotent_write_runs_its_side_effect_once():
    store, sent = IdempotencyStore(), []

    async def send(draft_id):
        sent.append(draft_id)
        return {"sent": draft_id}

    first = asyncio.run(run_with_policy(send, "d1", idempotency_key="send:d1", store=store))
    again = asyncio.run(run_with_policy(send, "d1", idempotency_key="send:d1", store=store))
    assert first == again == {"sent": "d1"}
    assert sent == ["d1"]  # the second call returned the stored result without sending again
    asyncio.run(run_with_policy(send, "d2", idempotency_key="send:d2", store=store))
    assert sent == ["d1", "d2"]


def test_failed_write_is_not_cached():
    store, calls = IdempotencyStore(), []

    async def fail_then_ok():
        calls.append(1)
        if len(calls) == 1:
            raise RetryableError("once")
        return "done"

    out = asyncio.run(
        run_with_policy(fail_then_ok, retries=1, idempotency_key="k", store=store, sleep=no_sleep)
    )
    assert out == "done" and store.get("k") == (True, "done")
