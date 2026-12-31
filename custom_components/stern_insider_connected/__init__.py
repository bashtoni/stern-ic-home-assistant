"""The Stern Insider Connected integration."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace import DOMAIN as LOVELACE_DOMAIN
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import SternConfigEntry, SternInsiderConnectedCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

CARD_URL = f"/{DOMAIN}/stern-leaderboard-card.js"


async def _async_register_lovelace_resource(hass: HomeAssistant) -> None:
    """Register the custom card as a Lovelace resource (storage mode only)."""
    # Get the Lovelace resources collection
    lovelace_data = hass.data.get(LOVELACE_DOMAIN)
    if lovelace_data is None:
        _LOGGER.debug("Lovelace not available, skipping resource registration")
        return

    resources = getattr(lovelace_data, "resources", None)
    if not isinstance(resources, ResourceStorageCollection):
        _LOGGER.debug("Lovelace not in storage mode, manual resource registration required")
        return

    # Check if resource already registered
    for resource in resources.async_items():
        if resource.get("url", "").startswith(CARD_URL):
            _LOGGER.debug("Stern Leaderboard card resource already registered")
            return

    # Read version from manifest
    manifest_path = Path(__file__).parent / "manifest.json"
    version = "0.0.0"
    if manifest_path.exists():
        with manifest_path.open() as f:
            manifest = json.load(f)
            version = manifest.get("version", version)

    # Register the resource
    resource_url = f"{CARD_URL}?v={version}"
    await resources.async_create_item({"res_type": "module", "url": resource_url})
    _LOGGER.info("Registered Stern Leaderboard card as Lovelace resource: %s", resource_url)


async def async_setup(hass: HomeAssistant, _config: ConfigType) -> bool:
    """Serve the dashboard card."""
    await hass.http.async_register_static_paths(
        [StaticPathConfig(f"/{DOMAIN}", str(Path(__file__).parent / "www"), cache_headers=False)]
    )
    await _async_register_lovelace_resource(hass)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: SternConfigEntry) -> bool:
    """Migrate old config entries."""
    if entry.version > 2:
        return False

    if entry.version == 1:
        # Username and password sign-in no longer works, so force reauthentication
        hass.config_entries.async_update_entry(entry, data={}, unique_id=None, version=2)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: SternConfigEntry) -> bool:
    """Set up Stern Insider Connected from a config entry."""
    coordinator = SternInsiderConnectedCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SternConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
