"""List customer records, a page at a time. Agents and admins only."""
import functions_framework
from pydantic import Field

from common import db
from common.auth import require_staff
from common.http import Reply, endpoint, parse_body
from common.models import NIC_PATTERN, READABLE_FIELDS, Strict


class Page(Strict):
    limit: int = Field(50, ge=1, le=100)
    after: str | None = Field(None, pattern=NIC_PATTERN)


@functions_framework.http
@endpoint("POST")
def read_customer_data(req):
    require_staff(req, roles=("agent", "admin"))
    page = parse_body(req, Page, allow_empty=True)
    query = db.client().collection("customers").order_by("nic")
    if page.after:
        query = query.start_after({"nic": page.after})
    rows = [doc.to_dict() for doc in query.limit(page.limit).stream()]
    customers = [{k: v for k, v in row.items() if k in READABLE_FIELDS} for row in rows]
    return Reply(data=customers, message="Customers retrieved")
