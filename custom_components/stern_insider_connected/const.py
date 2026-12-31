"""Constants for the Stern Insider Connected integration."""

from typing import Final

DOMAIN: Final = "stern_insider_connected"

# API URLs
SITE_URL: Final = "https://insider.sternpinball.com"
OIDC_CLIENT_ID: Final = "P3HEU9eRz5zrjI8c28n88adIDzyI"
OIDC_AUTHORIZE_URL: Final = f"https://auth.sternpinball.com/oauth2/v1/{OIDC_CLIENT_ID}/authorize"
# Stern only accepts its own site, so users paste the resulting address back
OIDC_REDIRECT_URL: Final = f"{SITE_URL}/auth/callback"
OIDC_LOGIN_FLOW: Final = "prd-sign-in-or-up"
OIDC_TOKEN_URL: Final = f"https://auth.sternpinball.com/oauth2/v1/{OIDC_CLIENT_ID}/token"
API_BASE_URL: Final = "https://cms.prd.sternpinball.io/api/v1/portal"
API_GAME_TEAMS_URL: Final = "https://api.prd.sternpinball.io/api/v1/portal"
API_MACHINES_URL: Final = f"{API_BASE_URL}/user_registered_machines/"
API_MACHINE_DETAILS_URL: Final = f"{API_BASE_URL}/game_machines/{{machine_id}}"
API_HIGH_SCORES_URL: Final = f"{API_BASE_URL}/game_machine_high_scores/"
API_TEAMS_URL: Final = f"{API_GAME_TEAMS_URL}/game_teams/"

# Configuration keys
CONF_REDIRECT_ADDRESS: Final = "redirect_address"
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_SCAN_INTERVAL: Final = "scan_interval"

# Default values
DEFAULT_SCAN_INTERVAL: Final = 30  # minutes
MIN_SCAN_INTERVAL: Final = 30  # minutes
MAX_SCAN_INTERVAL: Final = 1440  # minutes (24 hours)

# Token management
DEFAULT_TOKEN_LIFETIME: Final = 600  # seconds, used if Stern omits expires_in
TOKEN_EXPIRY_BUFFER: Final = 60  # seconds before expiry

# High score ranks
HIGH_SCORE_COUNT: Final = 5
HIGH_SCORE_NAMES: Final = {
    1: "Grand Champion",
    2: "High Score #1",
    3: "High Score #2",
    4: "High Score #3",
    5: "High Score #4",
}

# Events
EVENT_NEW_HIGH_SCORE: Final = "stern_insider_connected_new_high_score"
