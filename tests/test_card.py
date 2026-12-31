"""Tests for the dashboard card."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.lovelace import DOMAIN as LOVELACE_DOMAIN
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from custom_components.stern_insider_connected import _async_register_lovelace_resource
from custom_components.stern_insider_connected.const import DOMAIN

CARD = "/stern_insider_connected/stern-leaderboard-card.js"
OTHER = {"id": "other", "type": "module", "url": "/local/other-card.js"}


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    "saved",
    [
        [],
        [f"{CARD}?v=old"],
        [CARD, f"{CARD}?v=old", f"{CARD}?v=old"],
    ],
    ids=["new", "outdated", "duplicates"],
)
async def test_card_registered_once(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    saved: list[str],
) -> None:
    """Test the card has one current resource and others are left alone."""
    items = [{"id": str(n), "type": "module", "url": url} for n, url in enumerate(saved)]
    hass_storage["lovelace_resources"] = {
        "version": 1,
        "key": "lovelace_resources",
        "data": {"items": [OTHER, *items]},
    }
    # Not loaded yet, as at startup
    resources = ResourceStorageCollection(hass, AsyncMock())
    hass.data[LOVELACE_DOMAIN] = SimpleNamespace(resources=resources)
    integration = await async_get_integration(hass, DOMAIN)
    with patch.object(Path, "open", side_effect=AssertionError("blocking file access")):
        await _async_register_lovelace_resource(hass)

    urls = [resource["url"] for resource in resources.async_items()]
    assert urls == [OTHER["url"], f"{CARD}?v={integration.version}"]
