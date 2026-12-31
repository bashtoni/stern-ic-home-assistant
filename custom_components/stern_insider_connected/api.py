"""API client for Stern Insider Connected."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from datetime import UTC, datetime
import json
import logging
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import aiohttp

from homeassistant.helpers.config_entry_oauth2_flow import LocalOAuth2ImplementationWithPkce

from .const import (
    API_HIGH_SCORES_URL,
    API_MACHINE_DETAILS_URL,
    API_MACHINES_URL,
    API_TEAMS_URL,
    DEFAULT_TOKEN_LIFETIME,
    OIDC_AUTHORIZE_URL,
    OIDC_CLIENT_ID,
    OIDC_LOGIN_FLOW,
    OIDC_REDIRECT_URL,
    OIDC_TOKEN_URL,
    SITE_URL,
    TOKEN_EXPIRY_BUFFER,
)
from .models import HighScore, Machine, MachineDetails, TechAlert

_LOGGER = logging.getLogger(__name__)

_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:142.0) Gecko/20100101 Firefox/142.0"
_REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)


class SternAPIError(Exception):
    """Base exception for Stern API errors."""


class SternAuthenticationError(SternAPIError):
    """Authentication failed."""


class SternConnectionError(SternAPIError):
    """Connection to API failed."""


class SternInvalidAddressError(SternAPIError):
    """The pasted address is not from this sign-in."""


class SternSignIn:
    """A sign-in on Stern's website, completed by pasting back the final address."""

    def __init__(self) -> None:
        """Initialise the sign-in."""
        self._state = secrets.token_urlsafe(32)
        self.verifier = LocalOAuth2ImplementationWithPkce.generate_code_verifier()

    @property
    def url(self) -> str:
        """Return the address of Stern's sign-in page."""
        query = {
            "client_id": OIDC_CLIENT_ID,
            "redirect_uri": OIDC_REDIRECT_URL,
            "response_type": "code",
            "scope": "openid",
            "state": self._state,
            "code_challenge": LocalOAuth2ImplementationWithPkce.compute_code_challenge(
                self.verifier
            ),
            "code_challenge_method": "S256",
            "flow": OIDC_LOGIN_FLOW,
        }
        return f"{OIDC_AUTHORIZE_URL}?{urlencode(query)}"

    def get_code(self, address: str) -> str:
        """Return the one-time code from the address Stern redirected to."""
        try:
            query = parse_qs(urlsplit(address.strip()).query)
        except ValueError as err:
            raise SternInvalidAddressError("The address is not valid") from err
        if "code" not in query:
            raise SternInvalidAddressError("The address has no sign-in code")
        if query.get("state") != [self._state]:
            raise SternInvalidAddressError("The address is from a different sign-in")
        return query["code"][0]


def _parse_datetime(value: Any) -> datetime | None:
    """Parse a timestamp from Stern, assuming UTC if it has no offset."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _jwt_subject(token: str) -> str | None:
    """Return the subject of a JWT, without verifying its signature."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return None
    subject = claims.get("sub") if isinstance(claims, dict) else None
    return str(subject) if subject else None


class SternInsiderConnectedAPI:
    """API client for Stern Insider Connected."""

    def __init__(
        self,
        refresh_token: str = "",
        session: aiohttp.ClientSession | None = None,
        on_refresh_token: Callable[[str], None] | None = None,
    ) -> None:
        """Initialise the API client.

        Refresh tokens are single use: on_refresh_token receives each replacement.
        """
        self._refresh_token = refresh_token
        self._on_refresh_token = on_refresh_token
        self._session = session
        self._owns_session = session is None
        self._access_token: str | None = None
        self._token_expiry: float = 0
        self._auth_lock = asyncio.Lock()

    @property
    def refresh_token(self) -> str:
        """Return the current refresh token."""
        return self._refresh_token

    async def _ensure_session(self) -> aiohttp.ClientSession:
        """Ensure we have a valid session."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
            self._owns_session = True
        return self._session

    async def close(self) -> None:
        """Close the session if we own it."""
        if self._owns_session and self._session and not self._session.closed:
            await self._session.close()

    def _is_token_valid(self) -> bool:
        """Check if the current token is valid."""
        if not self._access_token:
            return False
        return time.time() < (self._token_expiry - TOKEN_EXPIRY_BUFFER)

    async def authenticate(self) -> None:
        """Exchange the refresh token for a new access token."""
        if not self._refresh_token:
            raise SternAuthenticationError("No Stern refresh token is stored")

        await self._async_get_tokens(
            {"grant_type": "refresh_token", "refresh_token": self._refresh_token}
        )

    async def authenticate_with_code(self, code: str, verifier: str) -> str:
        """Exchange the one-time code from a sign-in for tokens, returning the account ID."""
        await self._async_get_tokens(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": OIDC_REDIRECT_URL,
                "code_verifier": verifier,
            }
        )
        account_id = _jwt_subject(self._access_token or "")
        if not self._refresh_token or not account_id:
            raise SternConnectionError("Stern sign-in returned incomplete tokens")
        return account_id

    async def _async_get_tokens(self, grant: dict[str, str]) -> None:
        """Request tokens from Stern and store them."""
        session = await self._ensure_session()
        try:
            async with session.post(
                OIDC_TOKEN_URL,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                data={**grant, "client_id": OIDC_CLIENT_ID},
                allow_redirects=False,
                timeout=_REQUEST_TIMEOUT,
            ) as response:
                status = response.status
                body = await response.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise SternConnectionError(
                f"Failed to connect to Stern sign-in: {type(err).__name__}: {err}"
            ) from err

        try:
            result = json.loads(body)
        except ValueError:
            result = None
        if not isinstance(result, dict):
            result = {}

        if status != 200:
            error = result.get("error")
            if error == "invalid_grant":
                raise SternAuthenticationError(
                    f"Stern rejected the {grant['grant_type']}: "
                    f"{result.get('error_description')} ({result.get('errorCode')})"
                )
            raise SternConnectionError(f"Stern sign-in failed - status {status}, error {error}")

        # Store the replacement first, as the previous token no longer works
        new_refresh_token = result.get("refresh_token")
        if new_refresh_token and new_refresh_token != self._refresh_token:
            self._refresh_token = new_refresh_token
            if self._on_refresh_token is not None:
                self._on_refresh_token(new_refresh_token)

        access_token = result.get("access_token")
        if not access_token:
            raise SternConnectionError("Stern sign-in did not return an access token")

        self._access_token = access_token
        self._token_expiry = time.time() + (result.get("expires_in") or DEFAULT_TOKEN_LIFETIME)

    async def _ensure_authenticated(self) -> None:
        """Ensure we have a valid authentication token."""
        # Refresh tokens are single use, so never refresh concurrently
        async with self._auth_lock:
            if not self._is_token_valid():
                await self.authenticate()

    def _get_api_headers(self) -> dict[str, str]:
        """Get headers for API requests."""
        return {
            "User-Agent": _USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.5",
            "Referer": f"{SITE_URL}/",
            "Content-Type": "application/json",
            "Origin": SITE_URL,
            "Authorization": f"Bearer {self._access_token}",
        }

    async def _request(
        self,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> Any:
        """Make an authenticated request to the API."""
        await self._ensure_authenticated()
        session = await self._ensure_session()

        headers = self._get_api_headers()
        headers.update(kwargs.pop("headers", {}))

        try:
            async with session.request(method, url, headers=headers, **kwargs) as response:
                if response.status in (401, 403):
                    # Token may have expired, try re-authenticating once
                    self._access_token = None
                    await self._ensure_authenticated()
                    headers["Authorization"] = f"Bearer {self._access_token}"
                    async with session.request(
                        method, url, headers=headers, **kwargs
                    ) as retry_response:
                        if retry_response.status in (401, 403):
                            raise SternAuthenticationError(
                                f"Stern refused a new access token - status {retry_response.status}"
                            )
                        retry_response.raise_for_status()
                        return await retry_response.json()

                response.raise_for_status()
                return await response.json()

        except (aiohttp.ClientError, TimeoutError) as err:
            raise SternConnectionError(f"API request failed: {err}") from err

    async def get_machines(self) -> list[Machine]:
        """Get all machines for the authenticated user."""
        url = f"{API_MACHINES_URL}?group_type=home"
        data = await self._request("GET", url)

        machines = []
        # Response format: {"user": {"machines": [...]}}
        user_data = data.get("user", {})
        machines_list = user_data.get("machines", data.get("machines", []))

        for item in machines_list:
            # Get model and title info
            model = item.get("model", {})
            title = model.get("title", {})
            game_title = title.get("name", "Unknown")

            machine = Machine(
                machine_id=str(item.get("id", "")),
                name=game_title,
                game_title=game_title,
                image_url=title.get("default_backglass_image") or title.get("square_logo"),
                square_logo_url=title.get("square_logo"),
                variable_width_logo_url=title.get("variable_width_logo"),
                backglass_image_url=title.get("default_backglass_image"),
                background_image_url=title.get("primary_background"),
                gradient_start=title.get("gradient_start"),
                gradient_stop=title.get("gradient_stop"),
                location_id=(item.get("address") or {}).get("location_id"),
                online=item.get("online"),
                out_of_service=item.get("out_of_service"),
                last_played=_parse_datetime(item.get("last_played")),
            )
            machines.append(machine)

        return machines

    async def get_high_scores(self, machine_id: str) -> list[HighScore]:
        """Get high scores for a specific machine."""
        url = f"{API_HIGH_SCORES_URL}?machine_id={machine_id}"
        data = await self._request("GET", url)

        high_scores = []
        # Response has "high_score" key (singular)
        scores_list: list[dict[str, Any]] = data.get("high_score", [])

        for idx, item in enumerate(scores_list):
            # Get user info
            user: dict[str, Any] = item.get("user", {})
            # Score is a string in the API response
            score_value = item.get("score", "0")
            if isinstance(score_value, str):
                score_value = int(score_value) if score_value.isdigit() else 0

            score = HighScore(
                score_id=str(idx + 1),
                rank=idx + 1,
                score=score_value,
                player_name=user.get("username", "Unknown"),
                player_username=user.get("username", ""),
                player_initials=user.get("initials", "???"),
                avatar_url=user.get("avatar_url") or None,
            )
            high_scores.append(score)

        return high_scores[:5]

    async def get_machine_details(self, machine_id: str) -> MachineDetails:
        """Get the code version and tech alerts for a specific machine."""
        data = await self._request("GET", f"{API_MACHINE_DETAILS_URL}/{machine_id}")

        # The response includes private location and network details: do not expose it
        return MachineDetails(
            code_version=data.get("code_version") or None,
            active_tech_alerts=data.get("total_active_tech_alerts"),
            recent_tech_alerts=[
                TechAlert(
                    name=alert.get("name") or "",
                    message=alert.get("message") or "",
                    date=alert.get("date_of_event"),
                )
                for alert in data.get("last_seven_day_tech_alerts") or []
            ],
        )

    async def get_avatars(self, location_id: int) -> dict[str, str]:
        """Get avatar URLs, keyed by username, for the players at a location."""
        data = await self._request("GET", f"{API_TEAMS_URL}?location_id={location_id}")
        return {
            member["username"]: member["avatar_url"]
            for member in data.get("team") or []
            if member.get("username") and member.get("avatar_url")
        }
