"""Phone numbers for the SMS provider's numbering plan (country code 94), in E.164 digits."""
import re

from .errors import BadRequest

COUNTRY_CODE = "94"
_PREFIXES = (
    "71", "72", "75", "76", "77", "78",  # mobile
    "11", "21", "23", "24", "25", "26", "27", "31", "32", "33", "34", "35", "36", "37", "38",
    "41", "45", "47", "51", "52", "54", "55", "57", "63", "65", "66", "67", "81", "91",  # landline
)


def normalize(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("0"):
        digits = COUNTRY_CODE + digits[1:]
    elif len(digits) == 9:
        digits = COUNTRY_CODE + digits
    if not re.fullmatch(rf"{COUNTRY_CODE}\d{{9}}", digits) or digits[2:4] not in _PREFIXES:
        raise BadRequest("Invalid phone number")
    return digits


def masked(phone: str) -> str:
    return f"+{phone[:5]}****{phone[-3:]}"
