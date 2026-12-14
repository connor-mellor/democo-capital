"""Small helpers the back-office services share: waiting on an outside party, the two messages many processes publish, and background runs."""
import asyncio, datetime as dt, logging, math, random
from zoneinfo import ZoneInfo

from fastapi.responses import JSONResponse

from .. import db, queue

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
_tasks = set()


def regular_hours(now=None):
    """True during US regular trading hours (Eastern, weekdays 9:30-16:00)."""
    local = (now or dt.datetime.now(ET)).astimezone(ET)
    return local.weekday() < 5 and dt.time(9, 30) <= local.time() < dt.time(16, 0)


def around(median_s, sigma=.3):
    """A duration in seconds with a log-normal spread around the median."""
    return median_s * math.exp(random.gauss(0, sigma))


async def outside(seconds):
    """Wait as long as an outside party (a vendor, the bank, the card network) would take."""
    await asyncio.sleep(seconds)


async def notify(customer_id, kind, text):
    await queue.publish("notifications", kind, {"customer_id": customer_id, "text": text}, customer_id=customer_id, summary=text[:80])


async def request_sweep(account_id, customer_id, cause, delta):
    await queue.publish("sweeps", "sweep", {"account_id": account_id, "customer_id": customer_id, "cause": cause, "delta": round(delta, 2)},
                        customer_id=customer_id, summary=f"{cause} {delta:+.2f}")


def money(x):
    return f"${x:,.2f}"


def start_run(run_id, work):
    """Answer 202 at once and do `work()` in a task. `work` returns the run's detail; the runs row is then set completed, or failed when it raises."""

    async def go():
        try:
            detail = await work()
            await db.execute("UPDATE runs SET status = 'completed', detail = %s, ended_at = now() WHERE id = %s", detail, run_id)
        except Exception as e:
            log.exception("run %s failed", run_id)
            await db.execute("UPDATE runs SET status = 'failed', detail = %s, ended_at = now() WHERE id = %s", f"{type(e).__name__}: {e}"[:200], run_id)
    t = asyncio.create_task(go())
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return JSONResponse({"run_id": run_id, "status": "running"}, status_code=202)
