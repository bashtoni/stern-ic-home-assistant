"""Tests for the config flow, setup and coordinator."""

from __future__ import annotations

from collections.abc import Generator
from copy import deepcopy
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.stern_insider_connected.api import (
    SternAuthenticationError,
    SternConnectionError,
    SternInsiderConnectedAPI,
)
from custom_components.stern_insider_connected.const import (
    CONF_REDIRECT_ADDRESS,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    DOMAIN,
    OIDC_REDIRECT_URL,
)
from custom_components.stern_insider_connected.models import (
    HighScore,
    Machine,
)
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

API = "custom_components.stern_insider_connected.api.SternInsiderConnectedAPI"
COMPONENT = Path(__file__).parents[1] / "custom_components" / DOMAIN


@pytest.fixture(autouse=True)
def integration(
    hass: HomeAssistant,
    enable_custom_integrations: None,  # noqa: ARG001
) -> None:
    """Enable the integration without starting the frontend."""
    hass.config.components.update({"frontend", "http", "lovelace"})
    hass.http = AsyncMock()


@pytest.fixture
def authenticate(
    mock_machines: list[Machine], mock_high_scores: list[HighScore]
) -> Generator[AsyncMock]:
    """Mock Stern, replacing the refresh token on every sign-in."""

    async def _authenticate(self: SternInsiderConnectedAPI) -> None:
        if not self._refresh_token:
            raise SternAuthenticationError("missing")
        self._refresh_token += "+"
        if self._on_refresh_token:
            self._on_refresh_token(self._refresh_token)

    async def _with_code(self: SternInsiderConnectedAPI, code: str, _verifier: str) -> str:
        self._refresh_token = code
        await self.authenticate()
        return "account-1"

    async def _get_machines(self: SternInsiderConnectedAPI) -> list[Machine]:
        await self.authenticate()
        return mock_machines

    with (
        patch(f"{API}.authenticate", autospec=True, side_effect=_authenticate) as mock,
        patch(f"{API}.authenticate_with_code", autospec=True, side_effect=_with_code),
        patch(f"{API}.get_machines", autospec=True, side_effect=_get_machines),
        patch(f"{API}.get_high_scores", side_effect=lambda _: deepcopy(mock_high_scores)),
    ):
        yield mock


def _entry(hass: HomeAssistant, **kwargs: object) -> MockConfigEntry:
    """Add a config entry."""
    defaults = {"version": 2, "unique_id": "account-1", "data": {CONF_REFRESH_TOKEN: "old"}}
    entry = MockConfigEntry(domain=DOMAIN, **{**defaults, **kwargs})
    entry.add_to_hass(hass)
    return entry


async def _submit(hass: HomeAssistant, flow_id: str, address: str | None = None) -> dict:
    """Submit the address reached from the link on the form."""
    if address is None:
        form = await hass.config_entries.flow.async_configure(flow_id)
        link = urlsplit(form["description_placeholders"]["sign_in_url"])
        address = f"{OIDC_REDIRECT_URL}?code=new&state={parse_qs(link.query)['state'][0]}"
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_REDIRECT_ADDRESS: address}
    )
    await hass.async_block_till_done()
    return result


@pytest.mark.usefixtures("authenticate")
async def test_user_flow(
    hass: HomeAssistant,
) -> None:
    """Test setup stores the replacement token and creates sensors."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM

    result = await _submit(hass, result["flow_id"])

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id == "account-1"
    assert entry.state is ConfigEntryState.LOADED
    # Once for the flow, once for the first poll.
    assert entry.data == {CONF_REFRESH_TOKEN: "new++"}
    assert len(hass.states.async_all("sensor")) == 10


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (SternAuthenticationError("no"), "invalid_auth"),
        (SternConnectionError("no"), "cannot_connect"),
        (RuntimeError("bug"), "unknown"),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant,
    authenticate: AsyncMock,
    error: Exception,
    key: str,
) -> None:
    """Test failures are shown and can be retried."""
    working = authenticate.side_effect
    authenticate.side_effect = error
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await _submit(hass, result["flow_id"])
    assert result["errors"] == {"base": key}

    authenticate.side_effect = working
    result = await _submit(hass, result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_wrong_address(hass: HomeAssistant, authenticate: AsyncMock) -> None:
    """Test an unrelated address is refused, and the same link still works."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    link = result["description_placeholders"]["sign_in_url"]

    result = await _submit(hass, result["flow_id"], "https://insider.sternpinball.com/insider")
    assert result["errors"] == {CONF_REDIRECT_ADDRESS: "invalid_address"}
    assert result["description_placeholders"]["sign_in_url"] == link
    authenticate.assert_not_called()

    result = await _submit(hass, result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("authenticate")
async def test_user_flow_already_configured(
    hass: HomeAssistant,
) -> None:
    """Test the same account cannot be added twice."""
    _entry(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await _submit(hass, result["flow_id"])
    assert result["reason"] == "already_configured"


@pytest.mark.usefixtures("authenticate")
async def test_polling_saves_token_without_reloading(
    hass: HomeAssistant,
) -> None:
    """Test each replacement token is saved and does not reload the entry."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert entry.data == {CONF_REFRESH_TOKEN: "old++"}
    assert entry.runtime_data is coordinator


async def test_rejected_token_logs_reason_and_reauthenticates(
    hass: HomeAssistant, authenticate: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    """Test a token rejected while polling logs why and asks for a new sign-in."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)

    authenticate.side_effect = SternAuthenticationError("the reason")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert "the reason" in caplog.text
    [flow] = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH


@pytest.mark.usefixtures("authenticate")
async def test_version_1_migrates_and_reauthenticates(
    hass: HomeAssistant,
) -> None:
    """Test old entries drop the password and ask for a new sign-in."""
    entry = _entry(
        hass, version=1, unique_id="someone", data={"username": "someone", "password": "secret"}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 2
    assert entry.data == {}
    assert entry.state is ConfigEntryState.SETUP_ERROR
    [flow] = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH

    result = await _submit(hass, flow["flow_id"])

    assert result["reason"] == "reauth_successful"
    assert entry.unique_id == "account-1"
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.usefixtures("authenticate")
async def test_reauth_wrong_account(
    hass: HomeAssistant,
) -> None:
    """Test signing in to another account leaves the entry unchanged."""
    entry = _entry(hass, unique_id="account-2")
    result = await entry.start_reauth_flow(hass)
    result = await _submit(hass, result["flow_id"])
    assert result["reason"] == "wrong_account"
    assert entry.data == {CONF_REFRESH_TOKEN: "old"}


@pytest.mark.usefixtures("authenticate")
async def test_options_flow_reloads(
    hass: HomeAssistant,
) -> None:
    """Test changing the interval reloads the entry with it."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    before = entry.runtime_data

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 60}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    after = entry.runtime_data
    assert after is not before
    assert after.update_interval.total_seconds() == 3600


@pytest.mark.usefixtures("authenticate")
async def test_unload(hass: HomeAssistant) -> None:
    """Test unloading the entry."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_translations_match() -> None:
    """Test strings.json and the English translation stay in step."""
    strings = json.loads((COMPONENT / "strings.json").read_text())

    def expand(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: expand(item) for key, item in value.items()}
        if not value.startswith("[%key:component::"):
            return value
        target = strings
        for key in value.removeprefix("[%key:").removesuffix("%]").split("::")[2:]:
            target = target[key]
        return target

    assert expand(strings) == json.loads((COMPONENT / "translations/en.json").read_text())
