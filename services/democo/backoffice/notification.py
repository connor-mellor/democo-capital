"""notification-service: turns notification messages into the rows the app shows."""
from .. import db, queue
from ..app import create_app
from ._common import around, outside


async def handle(m):
    p = m["payload"]
    await outside(around(.04))
    await db.execute("INSERT INTO notifications (customer_id, kind, text) VALUES (%s, %s, %s)", p["customer_id"], m["kind"], p["text"])
    return "completed"


def build():
    return create_app(workers=[lambda: queue.worker("notifications", handle)])
