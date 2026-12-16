"""List customer records, a page at a time. Agents and admins only."""
import functions_framework
from pydantic import Field

from common.auth import require_staff
from common.http import Reply, endpoint, parse_body
from common.models import NIC_PATTERN, READABLE_FIELDS, Strict
from common.store import customers


class Page(Strict):
    limit: int = Field(50, ge=1, le=100)
    after: str | None = Field(None, pattern=NIC_PATTERN)


@functions_framework.http
@endpoint("POST")
def read_customer_data(req):
    require_staff(req, roles=("agent", "admin"))
    page = parse_body(req, Page, allow_empty=True)
    rows = customers.list_page(page.after, page.limit)
    records = [{k: v for k, v in row.items() if k in READABLE_FIELDS} for row in rows]
    return Reply(data=records, message="Customers retrieved")
