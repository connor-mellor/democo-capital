"""The fault settlement_lot_cache_leak (democo/backoffice/settlement.py): one Bronze customer with thousands of lots, and a settlement cycle that
keeps every merge until the fault is turned off. No database, no network, no real waits."""
import asyncio

import pytest

from democo import faults
from democo.backoffice import _common, settlement
from democo.seed import plans


def test_exactly_one_customer_has_thousands_of_lots_and_is_bronze():
    p = plans()
    heavy = [(plan, lots) for plan, lots in p if lots >= 1_000]
    assert len(heavy) == 1 and heavy[0][0] == "bronze"
    assert sum(plan == "bronze" for plan, _ in p) >= 8


@pytest.fixture
def run(monkeypatch):
    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(0))
    monkeypatch.setattr(_common.asyncio, "sleep", lambda s: real_sleep(0))
    monkeypatch.setattr(settlement, "_cgroup", lambda v2, v1: {"memory.max": 300 << 20, "memory.current": 100 << 20}[v2])
    monkeypatch.setattr(settlement, "_bronze_lots_per_s", [1e6])   # small records, so the test holds a few KiB
    monkeypatch.setattr(settlement, "_cycle", {"id": None, "armed": False, "results": None})
    state = {"fault": {"minutes": 20, "scan_s": 6}}

    async def get(name):
        return state["fault"] if name == settlement.FAULT else None
    monkeypatch.setattr(faults, "get", get)
    return state


def test_the_cycle_keeps_every_merge_until_the_fault_is_off(run):
    state = run
    heavy, small = {"id": "ACC-0036", "tax_lots": 2_500}, {"id": "ACC-0003", "tax_lots": 91}
    settlement.open_cycle(0, "clock", fault_on=False)   # a cycle that opened while the fault was off holds nothing
    asyncio.run(settlement.match_lots(small))
    assert settlement._cycle["results"] is None

    settlement.open_cycle(0, "manual run", fault_on=True)
    asyncio.run(settlement.match_lots(heavy))
    asyncio.run(settlement.match_lots(small))
    held = settlement._cycle["results"]
    assert held.records == 2591
    assert held.bytes == 2591 * held.record_bytes and held.bytes > 0

    state["fault"] = None   # the fixed release
    asyncio.run(settlement.match_lots(small))
    assert settlement._cycle["results"] is None
