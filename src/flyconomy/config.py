"""Application configuration, loaded from the environment."""

from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Runtime settings.

    Every field is read from an environment variable of the same name, prefixed
    with ``FLYCONOMY_``, or from a ``.env`` file in the working directory.
    """

    model_config = SettingsConfigDict(
        env_prefix="FLYCONOMY_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    discord_token: SecretStr = Field(
        min_length=1,
        description="Bot token from the Discord developer portal.",
    )
    database_path: Path = Field(
        default=Path("data/bot.db"),
        description="Path to the SQLite database file. Created if missing.",
    )
    command_prefix: str = Field(
        default="$",
        min_length=1,
        description="Prefix for classic text commands. Slash commands ignore this.",
    )
    timezone: str = Field(
        default="America/Chicago",
        description="IANA timezone used for embed timestamps.",
    )
    log_level: LogLevel = Field(default="INFO", description="Root logging level.")
    max_daily_payout: Annotated[int, Field(gt=0)] = Field(
        default=10_000,
        description=(
            "Ceiling on one account's daily interest. The payout is a percentage "
            "of the bank, which compounds, so this ceiling is what keeps a season "
            "from hyperinflating."
        ),
    )
    daily_payout_time: str = Field(
        default="08:00",
        description=(
            "24-hour clock time (HH:MM) the daily interest is paid each day, in "
            "the timezone setting."
        ),
    )
    season_auto_close: bool = Field(
        default=True,
        description=(
            "Close the season and wipe the economy at midnight on January 1, in the "
            "timezone setting. Off, it waits for the closeseason command."
        ),
    )
    lottery_ticket_price: Annotated[int, Field(gt=0)] = Field(
        default=10_000,
        description="Cost of one lottery entry. Every member may hold one per draw.",
    )
    lottery_rake: Annotated[float, Field(ge=0, le=1)] = Field(
        default=0.25,
        description=(
            "Share of the casino's net winnings added to the lottery pot. The "
            "remainder is destroyed, which is what keeps the casino a money sink."
        ),
    )
    lottery_draw_time: str = Field(
        default="18:00",
        description=(
            "24-hour clock time (HH:MM) the lottery draws each day, in the timezone setting."
        ),
    )
    lottery_announce_channel_id: Annotated[int, Field(gt=0)] | None = Field(
        default=None,
        description=(
            "Channel to announce each draw's winner in. Unset skips the announcement; "
            "the draw itself is unaffected either way."
        ),
    )
    guide_channel_id: Annotated[int, Field(gt=0)] | None = Field(
        default=None,
        description=(
            "Channel the bot posts the member-facing economy guide to, then "
            "edits in place whenever the guide's text changes. Unset publishes "
            "nothing, and the bot is otherwise unaffected."
        ),
    )
    creator_tax_rate: Annotated[float, Field(ge=0, le=1)] = Field(
        default=0.05,
        description=(
            "Share of the casino's net winnings paid to creator_tax_user_id. "
            "Carved out of the portion lottery_rake leaves for destruction, so "
            "the pot's cut and the total taken from a loss are unchanged. Has "
            "no effect until creator_tax_user_id is set."
        ),
    )
    creator_tax_user_id: Annotated[int, Field(gt=0)] | None = Field(
        default=None,
        description=(
            "The creator: the Discord user who receives what the economy pays "
            "its owner. Their bank is credited with creator_tax_rate of every "
            "casino loss, and they are DMed when a Flyxcoin run starts. Unset "
            "disables both, regardless of the configured rate -- one setting "
            "rather than two because there is only one creator, the same reason "
            "the daily interest shares the lottery's announcement channel."
        ),
    )
    transfer_tax_rate: Annotated[float, Field(ge=0, le=0.5)] = Field(
        default=0.05,
        description=(
            "Share of a `pay` transfer withheld as tax, mirroring "
            "economy.TRANSFER_TAX_RATE. Half feeds the lottery pot and half goes "
            "to creator_tax_user_id, so the money is redistributed rather than "
            "destroyed; the creator's half is destroyed instead while that "
            "setting is unset. Bounded well below 1 so a transfer always "
            "delivers more than it is taxed."
        ),
    )
    max_flx_buy: Annotated[int, Field(gt=0)] = Field(
        default=100,
        description=(
            "Ceiling on the Flyxcoin one member may buy in a day, mirroring "
            "economy.FLX_DAILY_BUY_CAP. The market mean-reverts and quotes one "
            "price to buyer and seller, so buying low and selling high is a "
            "round trip that pays a percentage of the member's whole bank. This "
            "ceiling is what keeps that linear over a season rather than "
            "compounding, in the same way max_daily_payout bounds the interest."
        ),
    )
    max_bet: Annotated[int, Field(gt=0)] = Field(
        default=100_000,
        description=(
            "Table limit: the most a member may stake on a single wager. Caps how "
            "far a doubling strategy can escalate, and bounds the damage any "
            "mispriced game can do before it is noticed."
        ),
    )
    casino_win_announce_min: Annotated[int, Field(ge=0)] = Field(
        default=10_000,
        description=(
            "Smallest profit or loss from a game played on the dashboard's "
            "casino page that is announced in the announcement channel. A game in "
            "Discord is seen where it is played; one on the page is not, and the "
            "server should hear about a wallet that just filled up or emptied "
            "either way."
        ),
    )
    rate_limit_actions: Annotated[int, Field(gt=0)] = Field(
        default=6,
        description="Game commands a member may run per rate_limit_seconds.",
    )
    rate_limit_seconds: Annotated[float, Field(gt=0)] = Field(
        default=10.0,
        description="Length of the rate limiting window, in seconds.",
    )
    dev_guild_id: Annotated[int, Field(gt=0)] | None = Field(
        default=None,
        description=(
            "Guild to sync slash commands to on startup. Guild syncs are instant, "
            "so set this while developing. Leave unset in production to sync globally."
        ),
    )
    dashboard_enabled: bool = Field(
        default=False,
        description=(
            "Serve the dashboard on port 8765. Visitors sign in with Discord: "
            "the bot's owner gets the market controls, server members a view "
            "without them. Needs dashboard_client_secret."
        ),
    )
    dashboard_client_secret: SecretStr | None = Field(
        default=None,
        description=(
            "OAuth2 client secret of the bot's application, from the Developer "
            "Portal's OAuth2 page. The dashboard will not start without it."
        ),
    )
    dashboard_url: str = Field(
        default="http://localhost:8765",
        description=(
            "Address the dashboard is opened at, with no trailing slash. Discord "
            "sends visitors back to <dashboard_url>/callback after they sign in, "
            "so that exact URL must be listed as a redirect in the Developer Portal."
        ),
    )
    api_host: str = Field(
        default="127.0.0.1",
        description=(
            "Interface the dashboard listens on. The Compose service sets "
            "0.0.0.0 inside the container and leaves exposure to its port mapping."
        ),
    )
    # NoDecode stops pydantic-settings from trying to read this as JSON, which
    # lets the validator below accept a plain comma-separated list.
    always_mine_user_ids: Annotated[frozenset[int], NoDecode] = Field(
        default_factory=frozenset,
        description=(
            "Members whose mine attempts always succeed. Comma-separated in the "
            "environment. Preserved from the original bot, which hardcoded one ID."
        ),
    )

    @field_validator(
        "dev_guild_id",
        "creator_tax_user_id",
        "lottery_announce_channel_id",
        "guide_channel_id",
        "dashboard_client_secret",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """Treat a blank value as unset.

        A commented-out setting in ``.env.example`` is usually left in place with
        an empty value, such as ``FLYCONOMY_DEV_GUILD_ID=``. Reading that as
        "not set" is what the reader means, and avoids failing startup over a
        line nobody filled in.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _check_creator_tax_fits(self) -> Settings:
        """Reject a creator tax that would need to come from more than exists.

        The tax is carved out of the share ``lottery_rake`` leaves for
        destruction, so the two must not add up to more than the whole take.
        """
        if self.lottery_rake + self.creator_tax_rate > 1:
            msg = (
                f"lottery_rake ({self.lottery_rake}) + creator_tax_rate "
                f"({self.creator_tax_rate}) must not exceed 1"
            )
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _check_dashboard_can_sign_in(self) -> Settings:
        """Refuse to serve a dashboard nobody could sign in to, rather than one without a login."""
        if self.dashboard_enabled and self.dashboard_client_secret is None:
            msg = "dashboard_enabled needs dashboard_client_secret for the Discord sign-in"
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _check_dashboard_is_encrypted(self) -> Settings:
        """Refuse a dashboard that would send its session cookie in the clear.

        Plain HTTP is only allowed to this machine's own loopback address, where
        nothing sits between the browser and the bot to read the cookie.
        """
        url = urlsplit(self.dashboard_url)
        local = url.scheme == "http" and _is_loopback(url.hostname or "")
        if self.dashboard_enabled and url.scheme != "https" and not local:
            msg = (
                "dashboard_url must be https:// unless it is this machine's loopback "
                f"address, not {self.dashboard_url}"
            )
            raise ValueError(msg)
        return self

    @field_validator("always_mine_user_ids", mode="before")
    @classmethod
    def _split_ids(cls, value: object) -> object:
        """Accept a comma-separated string of IDs from the environment."""
        if isinstance(value, str):
            return frozenset(int(part) for part in value.split(",") if part.strip())
        return value

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        """Reject a timezone the standard library cannot resolve."""
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            msg = f"unknown IANA timezone: {value!r}"
            raise ValueError(msg) from exc
        return value

    @field_validator("lottery_draw_time", "daily_payout_time")
    @classmethod
    def _validate_clock_time(cls, value: str, info: ValidationInfo) -> str:
        """Reject a scheduled time that isn't a plain 24-hour HH:MM."""
        import datetime

        try:
            datetime.datetime.strptime(value, "%H:%M")  # noqa: DTZ007 - format check only
        except ValueError as exc:
            msg = f"{info.field_name} must be HH:MM in 24-hour time, got {value!r}"
            raise ValueError(msg) from exc
        return value


def load_settings() -> Settings:
    """Build :class:`Settings` from the environment.

    Returns:
        The validated settings.

    Raises:
        pydantic.ValidationError: If a required variable is missing or invalid.
    """
    # Field values come from the environment, not from arguments.
    return Settings()


def _is_loopback(host: str) -> bool:
    """Whether ``host`` names this machine's loopback interface, and nothing else."""
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
