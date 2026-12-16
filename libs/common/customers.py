"""Customer-record helpers shared by the edit services."""
import re

from .errors import BadRequest, NotFound
from .logs import get_logger, mask
from .models import NIC_PATTERN
from .store import customers

log = get_logger("customers")


def nic_from_query(req) -> str:
    nic = req.args.get("nic", "")
    if not re.fullmatch(NIC_PATTERN, nic):
        raise BadRequest("Invalid or missing nic")
    return nic


def update_customer(nic: str, changes: dict, actor: str) -> dict:
    record = customers.update(nic, changes, actor)
    if record is None:
        raise NotFound("Customer not found")
    log.info("Customer %s fields %s updated by %s", mask(nic), sorted(changes), actor)
    return record
