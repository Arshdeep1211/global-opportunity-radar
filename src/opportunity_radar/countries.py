"""Resolve human country names and ISO 3166 codes to two-letter codes."""
import pycountry

ALIASES = {"uk": "GB", "great britain": "GB", "united states of america": "US",
           "usa": "US", "south korea": "KR", "north korea": "KP", "russia": "RU"}


def country_code(value):
    text = (value or "").strip()
    if not text:
        raise ValueError("Enter a country name or ISO country code.")
    alias = ALIASES.get(text.casefold())
    if alias:
        return alias
    try:
        return pycountry.countries.lookup(text).alpha_2
    except LookupError as exc:
        raise ValueError(f"Unknown country: {text}. Enter a full country name or ISO code.") from exc


def country_name(value):
    return pycountry.countries.get(alpha_2=country_code(value)).name
