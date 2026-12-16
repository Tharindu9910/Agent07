"""Update any editable customer field, including card number and status. Admins only."""
import functions_framework

from common.auth import require_staff
from common.customers import nic_from_query, update_customer
from common.http import Reply, endpoint, parse_body
from common.models import AdminCustomerUpdate


@functions_framework.http
@endpoint("POST")
def admin_edit_customer_data(req):
    staff = require_staff(req, roles=("admin",))
    changes = parse_body(req, AdminCustomerUpdate).model_dump(exclude_none=True)
    updated = update_customer(nic_from_query(req), changes, staff.subject)
    return Reply(data=updated, message="Successfully Updated")
