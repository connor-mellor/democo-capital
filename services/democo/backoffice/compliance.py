"""compliance-service: screens orders against the restricted list and transfers for money laundering."""

from pydantic import BaseModel

from .. import db
from ..app import create_app
from ._common import around, outside

VELOCITY_LIMIT = 50   # transfers in 24 hours


class Order(BaseModel):
    account_id: str
    symbol: str
    side: str
    quantity: float


class Aml(BaseModel):
    transfer_id: str
    account_id: str
    amount: float
    direction: str


def build():
    app = create_app()

    @app.post("/v1/compliance/screen-order")
    async def screen_order(b: Order):
        row = await db.fetchrow("SELECT reason FROM restricted_list WHERE symbol = %s", b.symbol)
        blocked = row is not None
        return {"allowed": not blocked, "reason": row["reason"] if row else None}

    @app.post("/v1/compliance/aml-screen")
    async def aml_screen(b: Aml):
        await outside(around(.07))
        n = await db.fetchval("SELECT count(*) FROM transfers WHERE account_id = %s AND created_at > now() - interval '1 day'", b.account_id)
        cleared = n <= VELOCITY_LIMIT
        return {"cleared": cleared, "reason": None if cleared else f"{n} transfers in 24 hours"}

    return app
