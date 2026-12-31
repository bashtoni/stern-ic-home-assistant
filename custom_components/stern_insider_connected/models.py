"""Data models for the Stern Insider Connected integration."""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class HighScore:
    """Represents a high score entry."""

    score_id: str
    rank: int
    score: int
    player_name: str
    player_username: str
    player_initials: str
    avatar_url: str | None = None


@dataclass
class TechAlert:
    """Represents a fault or notice reported by a machine."""

    name: str
    message: str
    date: str | None = None


@dataclass
class MachineDetails:
    """Represents the details only available for a single machine."""

    code_version: str | None = None
    active_tech_alerts: int | None = None
    recent_tech_alerts: list[TechAlert] = field(default_factory=list)


@dataclass
class Machine:
    """Represents a pinball machine."""

    machine_id: str
    name: str
    game_title: str
    image_url: str | None = None
    square_logo_url: str | None = None
    variable_width_logo_url: str | None = None
    backglass_image_url: str | None = None
    background_image_url: str | None = None
    gradient_start: str | None = None
    gradient_stop: str | None = None
    high_scores: list[HighScore] = field(default_factory=list)
    location_id: int | None = None
    online: bool | None = None
    out_of_service: bool | None = None
    last_played: datetime | None = None
    details: MachineDetails = field(default_factory=MachineDetails)
