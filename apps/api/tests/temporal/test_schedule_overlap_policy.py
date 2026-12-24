"""The Temporal Schedule must be built once, with a valid overlap policy.

Regression for ER-10 / FM-11: ``create_or_update_schedule`` assigned
``Schedule(...)`` twice. The dead first branch used ``ScheduleOverlapPolicy.SKIP``;
the live second branch used ``SchedulePolicy.OverlapPolicy.SKIP``, an attribute that
does not exist. The resulting ``AttributeError`` was swallowed by the function's
catch-all, so every schedule creation returned ``False`` whenever Temporal was
enabled - a silent failure, not a crash.
"""

from __future__ import annotations

import pathlib
from typing import Any

import pytest
from temporalio.client import ScheduleOverlapPolicy

from api.temporal import schedules


class _RecordingClient:
    """Captures the Schedule handed to ``create_schedule`` without a server."""

    def __init__(self) -> None:
        self.created: list[tuple[str, Any]] = []

    async def create_schedule(self, schedule_id: str, schedule: Any) -> None:
        self.created.append((schedule_id, schedule))

    def get_schedule_handle(self, schedule_id: str) -> Any:  # pragma: no cover
        raise AssertionError("the upsert path must not be reached on first create")


@pytest.fixture()
def recording_client(monkeypatch: pytest.MonkeyPatch) -> _RecordingClient:
    client = _RecordingClient()

    async def _get_client() -> _RecordingClient:
        return client

    monkeypatch.setattr(schedules, "_enabled", lambda: True)
    import api.temporal.client as client_module

    monkeypatch.setattr(client_module, "get_temporal_client", _get_client)
    return client


async def test_a_schedule_is_created_with_the_skip_overlap_policy(
    recording_client: _RecordingClient,
) -> None:
    created = await schedules.create_or_update_schedule(
        "job-1", "0 * * * *", "ws-1", payload={"agent_id": "a-1"}
    )

    assert created is True
    assert len(recording_client.created) == 1
    schedule_id, schedule = recording_client.created[0]
    assert schedule_id == "sched:ws-1:job-1"
    assert schedule.policy.overlap is ScheduleOverlapPolicy.SKIP


def test_the_schedule_is_constructed_exactly_once() -> None:
    source = pathlib.Path(schedules.__file__).read_text(encoding="utf-8")

    assert source.count("sched = Schedule(") == 1
    # The broken form reached the enum through SchedulePolicy, which has no
    # OverlapPolicy attribute. Pin both sides so the shape cannot come back.
    assert "ScheduleOverlapPolicy.SKIP" in source
    assert "SchedulePolicy.OverlapPolicy" not in source
