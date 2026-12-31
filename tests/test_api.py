"""Tests for the Stern Insider Connected API client."""

from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime
from hashlib import sha256
import json
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit

import aiohttp
import pytest

from custom_components.stern_insider_connected.api import (
    SternAPIError,
    SternAuthenticationError,
    SternConnectionError,
    SternInsiderConnectedAPI,
    SternInvalidAddressError,
    SternSignIn,
)
from custom_components.stern_insider_connected.const import OIDC_CLIENT_ID, OIDC_TOKEN_URL


def _jwt(subject: str) -> str:
    """Create an unsigned JWT."""
    payload = base64.urlsafe_b64encode(json.dumps({"sub": subject}).encode()).decode()
    return f"header.{payload.rstrip('=')}.signature"


def _response(status: int = 200, body: object = None) -> MagicMock:
    """Create an asynchronous aiohttp response context manager."""
    response = MagicMock()
    response.status = status
    response.text = AsyncMock(return_value=body if isinstance(body, str) else json.dumps(body))
    response.json = AsyncMock(return_value=body)
    response.__aenter__ = AsyncMock(return_value=response)
    response.__aexit__ = AsyncMock(return_value=None)
    return response


def _tokens(number: int = 1) -> dict[str, object]:
    """Create a token response."""
    return {
        "access_token": _jwt("account-1"),
        "refresh_token": f"refresh-{number}",
        "expires_in": 600,
    }


@pytest.fixture
def session() -> MagicMock:
    """Create a mock aiohttp session."""
    session = MagicMock()
    session.closed = False
    return session


@pytest.fixture
def stored() -> list[str]:
    """Collect the refresh tokens passed to the callback."""
    return []


@pytest.fixture
def api(session: MagicMock, stored: list[str]) -> SternInsiderConnectedAPI:
    """Create an API client."""
    return SternInsiderConnectedAPI("refresh-0", session, stored.append)


async def test_authenticate_stores_replacement_token(
    api: SternInsiderConnectedAPI, session: MagicMock, stored: list[str]
) -> None:
    """Test a refresh sends the current token and stores its replacement."""
    session.post.return_value = _response(body=_tokens())

    await api.authenticate()

    assert session.post.call_args.args == (OIDC_TOKEN_URL,)
    assert session.post.call_args.kwargs["data"] == {
        "grant_type": "refresh_token",
        "refresh_token": "refresh-0",
        "client_id": OIDC_CLIENT_ID,
    }
    assert session.post.call_args.kwargs["allow_redirects"] is False
    assert api.refresh_token == "refresh-1"
    assert stored == ["refresh-1"]
    assert api._is_token_valid()


def test_sign_in_address() -> None:
    """Test the code is only taken from an address for the same sign-in."""
    sign_in = SternSignIn()
    query = {key: value[0] for key, value in parse_qs(urlsplit(sign_in.url).query).items()}
    digest = sha256(sign_in.verifier.encode()).digest()
    assert query["code_challenge"] == base64.urlsafe_b64encode(digest).decode().rstrip("=")
    assert sign_in.verifier not in sign_in.url

    callback = query["redirect_uri"]
    assert sign_in.get_code(f" {callback}?code=a%2Bb&state={query['state']}\n") == "a+b"
    for address in (
        "",
        "http://[",
        callback,
        f"{callback}?code=abc",
        f"{callback}?code=abc&state=other",
        f"{callback}?error=access_denied&state={query['state']}",
    ):
        with pytest.raises(SternInvalidAddressError):
            sign_in.get_code(address)


async def test_authenticate_with_code(session: MagicMock) -> None:
    """Test a code is exchanged for tokens."""
    api = SternInsiderConnectedAPI(session=session)
    session.post.return_value = _response(body=_tokens())

    assert await api.authenticate_with_code("the-code", "the-verifier") == "account-1"

    assert session.post.call_args.kwargs["data"] == {
        "grant_type": "authorization_code",
        "code": "the-code",
        "redirect_uri": "https://insider.sternpinball.com/auth/callback",
        "code_verifier": "the-verifier",
        "client_id": OIDC_CLIENT_ID,
    }
    assert api.refresh_token == "refresh-1"


@pytest.mark.parametrize(
    "tokens",
    [{"access_token": _jwt("account-1")}, {"access_token": "opaque", "refresh_token": "refresh-1"}],
    ids=["no refresh token", "no account ID"],
)
async def test_authenticate_with_code_incomplete(
    session: MagicMock, tokens: dict[str, str]
) -> None:
    """Test a sign-in needs a refresh token and an account ID."""
    session.post.return_value = _response(body=tokens)
    with pytest.raises(SternConnectionError, match="incomplete"):
        await SternInsiderConnectedAPI(session=session).authenticate_with_code("code", "verifier")


async def test_replacement_kept_when_access_token_missing(
    api: SternInsiderConnectedAPI, session: MagicMock, stored: list[str]
) -> None:
    """Test the replacement is stored even if the response is incomplete."""
    session.post.return_value = _response(body={"refresh_token": "refresh-1"})

    with pytest.raises(SternConnectionError, match="did not return an access token"):
        await api.authenticate()

    assert stored == ["refresh-1"]


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (400, {"error": "invalid_grant"}, SternAuthenticationError),
        (400, {"error": "invalid_request"}, SternConnectionError),
        (503, "<html>unavailable</html>", SternConnectionError),
        (302, "", SternConnectionError),
        (200, "<html></html>", SternConnectionError),
    ],
)
async def test_authenticate_errors(
    api: SternInsiderConnectedAPI,
    session: MagicMock,
    stored: list[str],
    status: int,
    body: object,
    error: type[Exception],
) -> None:
    """Test only a rejected token counts as an authentication failure."""
    session.post.return_value = _response(status, body)

    with pytest.raises(error):
        await api.authenticate()

    assert api.refresh_token == "refresh-0"
    assert stored == []


@pytest.mark.parametrize("error", [aiohttp.ClientConnectionError("offline"), TimeoutError()])
async def test_authenticate_network_error(
    api: SternInsiderConnectedAPI, session: MagicMock, error: Exception
) -> None:
    """Test network failures are connection errors."""
    session.post.side_effect = error

    with pytest.raises(SternConnectionError, match="Failed to connect"):
        await api.authenticate()


async def test_authenticate_without_token(session: MagicMock) -> None:
    """Test a missing token needs a new sign-in."""
    with pytest.raises(SternAuthenticationError):
        await SternInsiderConnectedAPI("", session).authenticate()

    session.post.assert_not_called()


async def test_concurrent_requests_refresh_once(
    api: SternInsiderConnectedAPI, session: MagicMock
) -> None:
    """Test simultaneous requests do not reuse a single-use token."""
    session.post.return_value = _response(body=_tokens())

    await asyncio.gather(api._ensure_authenticated(), api._ensure_authenticated())

    assert session.post.call_count == 1


async def test_expired_token_refreshes_with_replacement(
    api: SternInsiderConnectedAPI, session: MagicMock
) -> None:
    """Test the second refresh uses the token returned by the first."""
    session.post.side_effect = [_response(body=_tokens(1)), _response(body=_tokens(2))]

    await api._ensure_authenticated()
    api._token_expiry = 0
    await api._ensure_authenticated()

    assert session.post.call_args.kwargs["data"]["refresh_token"] == "refresh-1"
    assert api.refresh_token == "refresh-2"


async def test_request_retries_after_unauthorised(
    api: SternInsiderConnectedAPI, session: MagicMock
) -> None:
    """Test a rejected access token is refreshed and the request retried."""
    session.post.side_effect = [_response(body=_tokens(1)), _response(body=_tokens(2))]
    machines = {"user": {"machines": [{"id": 7, "model": {"title": {"name": "Godzilla"}}}]}}
    session.request.side_effect = [_response(401, {}), _response(200, machines)]

    result = await api.get_machines()

    assert [machine.name for machine in result] == ["Godzilla"]
    assert session.post.call_count == 2


async def test_get_machines_status(api: SternInsiderConnectedAPI, session: MagicMock) -> None:
    """Test machine status fields, including unusable timestamps."""
    session.post.return_value = _response(body=_tokens())
    machines = [
        {
            "id": 1,
            "online": True,
            "out_of_service": False,
            "address": {"location_id": 9},
            "last_played": played,
        }
        for played in ("2026-12-26T09:00:00-06:00", "2026-12-26T15:00:00", "yesterday", None)
    ]
    session.request.return_value = _response(body={"user": {"machines": machines}})

    result = await api.get_machines()

    expected = datetime(2026, 12, 26, 15, tzinfo=UTC)
    assert [machine.last_played for machine in result] == [expected, expected, None, None]
    assert (result[0].online, result[0].out_of_service, result[0].location_id) == (True, False, 9)


async def test_get_machine_details_omits_private_data(
    api: SternInsiderConnectedAPI, session: MagicMock
) -> None:
    """Test only the needed details are kept."""
    session.post.return_value = _response(body=_tokens())
    session.request.return_value = _response(
        body={
            "code_version": "1.2.3",
            "total_active_tech_alerts": 1,
            "last_seven_day_tech_alerts": [
                {"name": "Switch", "message": "Stuck", "date_of_event": "2026-12-25"}
            ],
            "mac_address": "PRIVATE",
            "location": {"street_address": "PRIVATE"},
        }
    )

    details = await api.get_machine_details("1")

    assert (details.code_version, details.active_tech_alerts) == ("1.2.3", 1)
    assert details.recent_tech_alerts[0].message == "Stuck"
    assert "PRIVATE" not in repr(details)


async def test_get_avatars(api: SternInsiderConnectedAPI, session: MagicMock) -> None:
    """Test avatars are requested for a location and keyed by username."""
    session.post.return_value = _response(body=_tokens())
    team = [{"username": "ann", "avatar_url": "https://a"}, {"username": "bob", "avatar_url": ""}]
    session.request.return_value = _response(body={"team": team})

    assert await api.get_avatars(9) == {"ann": "https://a"}
    assert session.request.call_args.args[1].endswith("/game_teams/?location_id=9")


class TestAPIExceptions:
    """Tests for API exceptions."""

    def test_stern_api_error(self) -> None:
        """Test SternAPIError."""
        error = SternAPIError("Test error")
        assert str(error) == "Test error"

    def test_stern_authentication_error(self) -> None:
        """Test SternAuthenticationError."""
        error = SternAuthenticationError("Auth failed")
        assert str(error) == "Auth failed"
        assert isinstance(error, SternAPIError)

    def test_stern_connection_error(self) -> None:
        """Test SternConnectionError."""
        error = SternConnectionError("Connection failed")
        assert str(error) == "Connection failed"
        assert isinstance(error, SternAPIError)
