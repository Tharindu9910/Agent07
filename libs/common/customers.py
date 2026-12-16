"""Customer-record helpers shared by the edit services."""
import re
from datetime import datetime, timezone

from google.api_core.exceptions import NotFound as FirestoreNotFound

from . import db
from .errors import BadRequest, NotFound
from .logs import get_logger, mask
from .models import NIC_PATTERN

log = get_logger("customers")


def nic_from_query(req) -> str:
    nic = req.args.get("nic", "")
    if not re.fullmatch(NIC_PATTERN, nic):
        raise BadRequest("Invalid or missing nic")
    return nic


def update_customer(nic: str, changes: dict, actor: str) -> dict:
    ref = db.client().collection("customers").document(nic)
    try:
        ref.update({**changes, "last_update": datetime.now(timezone.utc), "updated_by": actor})
    except FirestoreNotFound:
        raise NotFound("Customer not found")
    log.info("Customer %s fields %s updated by %s", mask(nic), sorted(changes), actor)
    return ref.get().to_dict()
