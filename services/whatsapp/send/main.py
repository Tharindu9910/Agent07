"""Send a WhatsApp message from the business number. Agents and admins only."""
import functions_framework
from pydantic import Field

from common import ratelimit, whatsapp
from common.auth import require_staff
from common.http import Reply, endpoint, parse_body
from common.logs import get_logger, mask
from common.models import Strict

log = get_logger("whatsapp-send")


class OutgoingMessage(Strict):
    receiver_number: str = Field(pattern=r"^\+?\d{8,15}$")
    msg_body: str = Field(min_length=1, max_length=4096)


@functions_framework.http
@endpoint("POST")
def send_whatsapp_msg(req):
    staff = require_staff(req, roles=("agent", "admin"))
    body = parse_body(req, OutgoingMessage)
    ratelimit.hit("whatsapp-send:staff", staff.subject, limit=60, window=60)
    whatsapp.send_text(body.receiver_number.lstrip("+"), body.msg_body)
    log.info("%s sent a WhatsApp message to %s", staff.subject, mask(body.receiver_number))
    return Reply(data="SENT", message="Message sent successfully")
