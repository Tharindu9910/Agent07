"""Delete a customer record. Admins only."""
import functions_framework

from common.auth import require_staff
from common.customers import nic_from_query
from common.errors import NotFound
from common.http import Reply, endpoint
from common.logs import get_logger, mask
from common.store import customers

log = get_logger("customer-delete")


@functions_framework.http
@endpoint("DELETE")
def remove_customer(req):
    staff = require_staff(req, roles=("admin",))
    nic = nic_from_query(req)
    if not customers.delete(nic, actor=staff.subject):
        raise NotFound("Customer not found")
    log.info("Customer %s deleted by %s", mask(nic), staff.subject)
    return Reply(data="Successful", message="Customer Removed")
