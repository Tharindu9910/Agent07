"""Request schemas shared across services. Unknown fields are refused everywhere."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

STRICT = ConfigDict(extra="forbid", str_strip_whitespace=True)

# Document IDs: no "/" or other path characters.
NIC_PATTERN = r"^[A-Za-z0-9]{5,20}$"
CARD_PATTERN = r"^[A-Za-z0-9-]{4,32}$"
PHONE_PATTERN = r"^\+?[0-9][0-9 ()-]{6,19}$"
SESSION_PATTERN = r"^[A-Za-z0-9:_-]{1,128}$"
EMAIL_PATTERN = r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$"

CARD_STATUSES = ("active", "blocked", "lost")
CardStatus = Literal["active", "blocked", "lost"]

# Fields a service may read from a customer record.
READABLE_FIELDS = (
    "nic", "phone_number", "card_number", "status", "name", "email", "address",
    "created_at", "last_update",
)


def _normalize_status(value):
    return value.strip().lower() if isinstance(value, str) else value


class Strict(BaseModel):
    model_config = STRICT


class CustomerContact(Strict):
    """Fields a customer may change about themselves (also the agent tools' limit)."""
    name: str | None = Field(None, min_length=1, max_length=120)
    email: str | None = Field(None, pattern=EMAIL_PATTERN, max_length=254)
    address: str | None = Field(None, min_length=1, max_length=300)

    @model_validator(mode="after")
    def _not_empty(self):
        if not self.model_dump(exclude_none=True):
            raise ValueError("No fields to update")
        return self


class CustomerUpdate(CustomerContact):
    """Fields an agent may change."""
    phone_number: str | None = Field(None, pattern=PHONE_PATTERN)


class AdminCustomerUpdate(CustomerUpdate):
    """Fields an admin may change."""
    card_number: str | None = Field(None, pattern=CARD_PATTERN)
    status: CardStatus | None = None

    _status = field_validator("status", mode="before")(_normalize_status)


class CustomerCreate(Strict):
    nic: str = Field(pattern=NIC_PATTERN)
    phone_number: str = Field(pattern=PHONE_PATTERN)
    card_number: str | None = Field(None, pattern=CARD_PATTERN)
    status: CardStatus = "active"
    name: str | None = Field(None, min_length=1, max_length=120)
    email: str | None = Field(None, pattern=EMAIL_PATTERN, max_length=254)
    address: str | None = Field(None, min_length=1, max_length=300)

    _status = field_validator("status", mode="before")(_normalize_status)


class CustomerFieldsQuery(Strict):
    nic: str = Field(pattern=NIC_PATTERN)
    fields: list[Literal[READABLE_FIELDS]] = Field(default_factory=list, max_length=len(READABLE_FIELDS))
