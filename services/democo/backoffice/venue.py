"""venue-gateway: sends an order to a trading venue (a fake FIX session) and returns the executions."""
import asyncio, random

from pydantic import BaseModel

from .. import faults
from ..app import ApiError, create_app
from ._common import around, regular_hours

VENUES = [("XNYS", .5), ("XNAS", .4), ("ARCX", .1)]
HOLD_S = 7.0   # past the order-router's 6 s limit


class Order(BaseModel):
    trade_id: str
    symbol: str
    side: str
    quantity: float
    price: float


def split(total, n):
    """total shares in n parts, each at least 1."""
    cuts = sorted(random.sample(range(1, total), n - 1)) if n > 1 else []
    return [b - a for a, b in zip([0] + cuts, cuts + [total])]


def build():
    app = create_app()

    @app.post("/v1/venue/orders")
    async def new_order(b: Order):
        venue = "ARCX" if not regular_hours() else random.choices([v for v, _ in VENUES], [w for _, w in VENUES])[0]
        qty = int(b.quantity)
        slow = await faults.factor("venue_slow")
        if await faults.hit("venue_timeout"):
            # the venue accepts the order and never sends an execution report
            await asyncio.sleep(HOLD_S)
            raise ApiError(504, "venue_timeout", "no execution report")
        await asyncio.sleep(around(.04 * slow))
        nfill = min(qty, random.choices([1, 2, 3], [.6, .3, .1])[0])
        cancelled = nfill >= 2 and random.random() < .02   # the last part of the order is cancelled by the venue
        fills = []
        for i, q in enumerate(split(qty, nfill)):
            await asyncio.sleep(around(.06 * slow))
            cut = cancelled and i == nfill - 1
            price = round(b.price * random.uniform(.998, 1.002), 2)
            if not cut:
                fills.append({"quantity": q, "price": price})
        status = "partially_filled" if cancelled else "filled"
        return {"venue": venue, "status": status, "fills": fills}

    return app
