"""Create a customer record. Agents and admins only; an existing record is never overwritten."""
from datetime import datetime, timezone

import functions_framework
from google.api_core.exceptions import AlreadyExists

from common import db
from common.auth import require_staff
from common.errors import Conflict
from common.http import Reply, endpoint, parse_body
from common.logs import get_logger, mask
from common.models import CustomerCreate

log = get_logger("customer-add")


@functions_framework.http
@endpoint("POST")
def add_customer_data(req):
    staff = require_staff(req, roles=("agent", "admin"))
    record = parse_body(req, CustomerCreate).model_dump(exclude_none=True)
    record.update(created_by=staff.subject, created_at=datetime.now(timezone.utc))
    try:
        db.client().collection("customers").document(record["nic"]).create(record)
    except AlreadyExists:
        raise Conflict("A customer with this NIC already exists")
    log.info("Customer %s created by %s", mask(record["nic"]), staff.subject)
    return Reply(data=record, message="Customer created")
