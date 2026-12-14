"""Settings and the list of services. Everything comes from the environment; nothing is read at import time except defaults."""
import os

VERSION = "0.1.0"
MODEL = os.environ.get("DEMOCO_MODEL_NAME", "claude-haiku-4-5-20251001")   # the model of every agent that DEMOCO_AGENT_MODELS does not name
PROVIDER = "anthropic"
CONTEXT_LIMIT_TOKENS = 200_000
TOOL_LIMIT_S = 8.0
MAX_ATTEMPTS = 3
HOLD_AMOUNT_USD = 10_000
LATEST_APP_VERSION = "0.2.0-demo"
HANG_CAP_S = 300.0   # concierge-api gives up on the Concierge after this long
SPECIALIST_LIMIT_S = HANG_CAP_S - 30   # the Concierge gives up on a specialist after this long, and still has time to answer

# name -> kind, module that holds `app`, port when everything runs on one machine (DEMOCO_LOCAL=1)
SERVICES = {
    "concierge-api": ("edge", "democo.api", 9000),
    "concierge-orchestrator": ("agent", "democo.agents.service", 9001),
    "portfolio-specialist": ("agent", "democo.agents.service", 9002),
    "trades-specialist": ("agent", "democo.agents.service", 9003),
    "transfers-specialist": ("agent", "democo.agents.service", 9004),
    "rebalance-specialist": ("agent", "democo.agents.service", 9005),
    "ticket-specialist": ("agent", "democo.agents.service", 9006),
    "portfolio-service": ("backend", "democo.backends.portfolio", 9010),
    "trades-service": ("backend", "democo.backends.trades", 9011),
    "transfers-service": ("backend", "democo.backends.transfers", 9012),
    "ticket-status-service": ("backend", "democo.backends.tickets", 9013),
    "order-router": ("backoffice", "democo.backoffice.order_router", 9020),
    "ledger-service": ("backoffice", "democo.backoffice.ledger", 9021),
    "compliance-service": ("backoffice", "democo.backoffice.compliance", 9022),
    "venue-gateway": ("backoffice", "democo.backoffice.venue", 9023),
    "fraud-service": ("backoffice", "democo.backoffice.fraud", 9024),
    "ach-gateway": ("backoffice", "democo.backoffice.ach", 9025),
    "sweep-service": ("backoffice", "democo.backoffice.sweep", 9026),
    "wallet-balance-service": ("backoffice", "democo.backoffice.wallet", 9027),
    "settlement-service": ("backoffice", "democo.backoffice.settlement", 9028),
    "notification-service": ("backoffice", "democo.backoffice.notification", 9029),
    "market-data-service": ("backoffice", "democo.backoffice.market_data", 9030),
}
# queue -> the service that consumes it
QUEUES = {"orders": "order-router", "transfers.outbound": "transfers-service", "sweeps": "sweep-service", "ach.returns": "ach-gateway",
          "settlement.instructions": "settlement-service", "notifications": "notification-service"}


def model_for(agent):
    """The model an agent calls: its entry in DEMOCO_AGENT_MODELS ("PortfolioSpecialist=claude-opus-4-1-20250805,Concierge=claude-sonnet-4-5-20250929"), else MODEL."""
    pairs = [p.strip() for p in os.environ.get("DEMOCO_AGENT_MODELS", "").split(",") if p.strip()]
    if any("=" not in p for p in pairs):
        raise ValueError(f"DEMOCO_AGENT_MODELS must be Agent=model pairs separated by commas, not {os.environ['DEMOCO_AGENT_MODELS']!r}")
    return dict(tuple(x.strip() for x in p.split("=", 1)) for p in pairs).get(agent, MODEL)


def service_name():
    return os.environ.get("SERVICE_NAME", "unknown-service")


def environment():
    return os.environ.get("DEMOCO_ENV", "demo")


_version = VERSION


def version():
    return _version


def set_version(v):
    global _version
    _version = v


def url(service):
    """Base URL of another service: its Kubernetes Service, or a local port when DEMOCO_LOCAL=1."""
    if os.environ.get("DEMOCO_LOCAL") == "1":
        return f"http://127.0.0.1:{SERVICES[service][2]}"
    return f"http://{service}:8080"


def database_url():
    return os.environ.get("DATABASE_URL", "postgresql://democo:democo@127.0.0.1:5432/democo")
