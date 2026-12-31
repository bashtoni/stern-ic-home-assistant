"""Tests for the new high score event."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from custom_components.stern_insider_connected.const import DOMAIN, EVENT_NEW_HIGH_SCORE
from custom_components.stern_insider_connected.coordinator import SternInsiderConnectedCoordinator

REQUEST = "custom_components.stern_insider_connected.api.SternInsiderConnectedAPI._request"


@pytest.fixture
async def coordinator(hass: HomeAssistant) -> SternInsiderConnectedCoordinator:
    """Create a coordinator."""
    entry = MockConfigEntry(domain=DOMAIN, data={"username": "user", "password": "pass"})
    entry.add_to_hass(hass)
    return SternInsiderConnectedCoordinator(hass, entry)


async def test_get_high_scores_ids(coordinator: SternInsiderConnectedCoordinator) -> None:
    """Test scores are identified by player and score, not by rank."""
    scores = [
        {"score": "200", "user": {"username": "ann", "initials": "ANN", "avatar_url": None}},
        {"score": "100", "user": {"username": None, "initials": "BOB"}},
        {"score": "50", "user": None},
    ]
    with patch(REQUEST, return_value={"high_score": scores}):
        result = await coordinator.api.get_high_scores("1")

    assert [score.score_id for score in result] == ["ann-200", "BOB-100", "???-50"]
    assert [score.player_name for score in result] == ["ann", "Unknown", "Unknown"]


async def test_new_high_score_event(
    hass: HomeAssistant, coordinator: SternInsiderConnectedCoordinator
) -> None:
    """Test only genuinely new scores fire an event."""
    events = async_capture_events(hass, EVENT_NEW_HIGH_SCORE)

    async def poll(*scores: int) -> list[tuple[int, int]]:
        """Poll with these scores and return the rank and score of each event."""
        events.clear()
        responses = {
            "user_registered_machines": {"user": {"machines": [{"id": 1}]}},
            "game_machine_high_scores": {
                "high_score": [
                    {"score": str(score), "user": {"username": "ann"}} for score in scores
                ]
            },
        }

        async def request(_method: str, url: str, **_kwargs: Any) -> dict[str, Any]:
            return next((body for path, body in responses.items() if path in url), {})

        with patch(REQUEST, side_effect=request):
            await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert coordinator.last_update_success
        return [(event.data["rank"], event.data["score"]) for event in events]

    # The first update only sets the baseline
    assert await poll(500, 400, 300, 200, 100) == []
    assert await poll(500, 400, 300, 200, 100) == []

    # A new Grand Champion pushes the others down, which must stay silent
    assert await poll(600, 500, 400, 300, 200) == [(1, 600)]

    # A temporarily empty list must not make every score look new
    assert await poll() == []
    assert await poll(600, 500, 400, 300, 200) == []
