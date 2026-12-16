"""Read chosen fields of one customer. Admins only.

The agent does not call this: its tools read through the verified-session
guardrails in services/agent-tools/tools.py instead.
"""
import functions_framework

from common import db
from common.auth import require_staff
from common.errors import NotFound
from common.http import Reply, endpoint, parse_body
from common.logs import get_logger, mask
from common.models import READABLE_FIELDS, CustomerFieldsQuery

log = get_logger("customer-admin-read")


@functions_framework.http
@endpoint("POST")
def admin_read_customer_data(req):
    caller = require_staff(req, roles=("admin",))
    query = parse_body(req, CustomerFieldsQuery)
    snapshot = db.client().collection("customers").document(query.nic).get()
    if not snapshot.exists:
        raise NotFound("Customer not found")
    record = snapshot.to_dict()
    fields = query.fields or READABLE_FIELDS
    log.info("%s read customer %s", caller.subject, mask(query.nic))
    return Reply(data={name: record.get(name) for name in fields}, message="Data retrieved successfully")
