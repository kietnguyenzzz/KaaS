"""Shared enums used across domain models."""

from enum import StrEnum


class Platform(StrEnum):
    TIKTOK = "tiktok"
    FACEBOOK = "facebook"
    YOUTUBE_SHORTS = "youtube_shorts"
    THREADS = "threads"


class Market(StrEnum):
    """Target market; determines content language and default currency."""

    VN = "vn"
    INTERNATIONAL = "international"


MARKET_DEFAULTS: dict[Market, tuple[str, str]] = {
    # market -> (language code, ISO 4217 currency)
    Market.VN: ("vi", "VND"),
    Market.INTERNATIONAL: ("en", "USD"),
}
