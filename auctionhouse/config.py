"""Explicit runtime dependencies, not environment-backed standalone settings.

Only the future Guildwatch configuration adapter may construct live settings.
No credentials, provider or market polling is enabled by importing this module.
"""
from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class Settings:
    connect_factory: Callable = field(repr=False, compare=False)
    region: str
    ruleset: int
    house: int
    faction: str
    poll_minutes: int = 15
    ai_minutes: int = 30
    news_minutes: int = 15
    provider: str = "none"
    model: str = ""
    ai_key: str = field(default="", repr=False)
    blizzard_id: str = field(default="", repr=False)
    blizzard_secret: str = field(default="", repr=False)
    ai_daily_limit: int = 120
    news_enabled: bool = False
    item_locale: str = "de_DE"
    activation_check: Callable | None = field(default=None,repr=False,compare=False)

    def __post_init__(self):
        if self.activation_check is not None and not callable(self.activation_check):
            raise ValueError("Invalid activation guard")
        if not callable(self.connect_factory):
            raise ValueError("Explicit Guildwatch connection factory required")
        if self.region not in {"eu", "us", "kr", "tw"}:
            raise ValueError("Invalid market region")
        if self.faction not in {"alliance", "horde", "blackwater"}:
            raise ValueError("Invalid market faction")
        if self.provider not in {"none", "nvidia", "google", "openai"}:
            raise ValueError("Invalid AI provider")
        if self.item_locale not in {"de_DE", "en_GB"}:
            raise ValueError("Invalid item locale")
        for value, lower, upper in (
            (self.ruleset, 1, 1000), (self.house, 1, 10000),
            (self.poll_minutes, 5, 1440), (self.ai_minutes, 10, 1440),
            (self.news_minutes, 10, 1440), (self.ai_daily_limit, 1, 2000),
        ):
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError("AH setting outside supported range")
        if type(self.news_enabled) is not bool:
            raise ValueError("Invalid news enabled flag")
        for value, maximum in ((self.blizzard_id, 256), (self.blizzard_secret, 512),
                               (self.ai_key, 4096), (self.model, 256)):
            if not isinstance(value, str) or len(value) > maximum or any(ord(char) < 32 or ord(char) == 127 for char in value):
                raise ValueError("Invalid AH credential or model")

    def require_active(self):
        if self.activation_check is not None:
            self.activation_check()

    @property
    def market(self):
        return f"{self.region}:{self.ruleset}:{self.house}"

    @property
    def ai_issue(self):
        if self.provider == "none":
            return "Kein KI-Anbieter ausgewählt"
        if not self.model.strip():
            return "KI-Modell fehlt"
        if not self.ai_key.strip():
            return "KI-API-Schlüssel fehlt"
        return None

    @property
    def ai_enabled(self):
        return self.ai_issue is None
