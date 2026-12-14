"""A whale's valuation: the per-asset tool makes the history grow until the model rejects it. Also the service version a release flag stores.
No database, no network, no waits."""
import asyncio, re

from democo import api, config, db, faults
from democo.agents import loop, tools
from democo.agents.loop import ToolResult
from democo.model import jd

ASSETS = [{"asset_id": f"AST-{i:06d}", "symbol": f"SYM{i}", "name": f"Symbol {i} Holdings"} for i in range(120)]
QUESTION = "Value every asset in account ACC-0058, one asset at a time, and report each valuation."


async def fake_backend(name, args):
    """What portfolio-service answers: the shapes of backends/portfolio.py."""
    if name == "list_assets":
        r = {"account_id": args["account_id"], "assets": ASSETS}
    elif name == "get_asset_valuation":
        a = next(a for a in ASSETS if a["asset_id"] == args["asset_id"])
        r = {**a, "quantity": 10, "price": 5.0, "market_value": 50.0, "as_of": "2026-11-19", "closes": [{"date": f"2025-{d:05d}", "close": 5.0 + d / 1000} for d in range(300)]}
    elif name == "get_asset_positions":
        r = [{"asset": s, "position": 50.0} for s in args["assets"]]
    else:
        raise KeyError(name)
    return ToolResult(jd(r), data=r)


def whale_turn(monkeypatch):
    """The result of a valuation run over 120 assets."""
    monkeypatch.setenv("DEMOCO_MODEL_SPEED", "0")
    monkeypatch.setattr(tools, "backend", fake_backend)

    async def no_faults(name):
        return None
    monkeypatch.setattr(faults, "get", no_faults)
    return asyncio.run(loop.run(tools.specialist("portfolio-specialist"), [{"role": "user", "content": QUESTION}], {}))


def test_whale_valuation(monkeypatch):
    res = whale_turn(monkeypatch)
    if "get_asset_positions" in res.used:   # one bulk call
        assert res.used == ["list_assets", "get_asset_positions"] and res.outcome == "ok"
        assert res.answer == "All 120 assets are valued. Together they are worth $6,000.00."
        bulk = next(c for c in res.calls if c["tool"] == "get_asset_positions")
        assert bulk["arguments"]["assets"] == [a["symbol"] for a in ASSETS]
        assert set(re.findall(r'"(\w+)":', bulk["result"])) == {"asset", "position"}
    else:                                   # one asset at a time: the history grows by every valuation until the model rejects it
        assert set(res.used) == {"list_assets", "get_asset_valuation"}
        assert res.outcome == "context_overflow"


def test_only_a_release_flag_changes_the_service_version(monkeypatch):
    stored = []

    async def execute(sql, *args, **kw):
        stored.append(args[0].obj)
    monkeypatch.setattr(db, "execute", execute)
    was = config.version()
    asyncio.run(api.change_marker("venue_slow", 0))
    assert stored == [] and config.version() == was
    monkeypatch.setattr(api, "RELEASE_FLAGS", {"app_hang_on_send"})
    asyncio.run(api.change_marker("app_hang_on_send", 0))
    assert len(stored) == 1 and stored[0] != was and config.version() == stored[0]
