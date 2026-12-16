"""Delete a customer record. Admins only."""
import functions_framework

from common import db
from common.auth import require_staff
from common.customers import nic_from_query
from common.errors import NotFound
from common.http import Reply, endpoint
from common.logs import get_logger, mask

log = get_logger("customer-delete")


@functions_framework.http
@endpoint("DELETE")
def remove_customer(req):
    staff = require_staff(req, roles=("admin",))
    nic = nic_from_query(req)
    ref = db.client().collection("customers").document(nic)
    if not ref.get().exists:
        raise NotFound("Customer not found")
    ref.delete()
    log.info("Customer %s deleted by %s", mask(nic), staff.subject)
    return Reply(data="Successful", message="Customer Removed")
