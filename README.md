# DemoCo Capital

A pretend broker. It has a web app, a chat with a "Concierge" agent, five specialist agents, 22 small services, queues and a load generator that plays 60 customers. Nothing in it reaches a real trading system, bank or model provider: the money, the venue, the bank and the model are all simulated.

| Where | What |
| --- | --- |
| `SPEC.md` | The public API, the people and the chat cards |
| `services/INTERNALS.md` | Tables, queue messages, internal routes and the back-office processes |
| `services/democo/` | All Python code. One image; `python -m democo.run <service>` starts one service |
| `services/democo/agents/` | The agent loop, the tools, and `policies.py`: what the scripted model "decides" |
| `services/democo/model.py` | The simulated model call: tokens, latency, HTTP 429, the context window |
| `web/` | The React app and its nginx image |
| `k8s/` | Manifests for the namespace `democo`. `services.generated.yaml` is written by `scripts/render_services.py` |

## People

There are no passwords: the sign-in page lists everyone, and each browser tab keeps its own person.

- Account holders `CUS-0001` to `CUS-0060`
- Support `SUP-ava`, `SUP-ben`
- Operations `OPS-kai`, `OPS-mia`: service health, queues, the load generator
- Compliance `CMP-lee`

## Run it on Kubernetes

```sh
scripts/build-images.sh        # democo-services:dev and democo-web:dev, saved to .build/
kubectl apply -k k8s
```

The web app is a NodePort on 30080.

## Telemetry

The services and the load generator send traces with OpenTelemetry to an OpenTelemetry Collector in the cluster. The collector sends the traces through Refinery, Honeycomb's tail sampler, which keeps every trace with a problem and samples the healthy ones, and Refinery sends them on to Honeycomb. Each request gets a server span from FastAPI's built-in telemetry, and the calls between services carry the trace on (`democo/telemetry.py`), so a customer's request from the load generator is one trace across every service it touches.

- `k8s/config.yaml` sets `OTEL_EXPORTER_OTLP_ENDPOINT` to `http://otel-collector:4318`, the collector (`k8s/otel-collector.yaml`). It batches the spans, holds them and retries while Honeycomb can't be reached, and is the only pod with the ingest key. The key comes from the Secret `honeycomb`; create it from a git-ignored `.env` that holds `HONEYCOMB_API_KEY=...`:

  ```sh
  kubectl -n democo create secret generic honeycomb --from-env-file=.env
  kubectl -n democo rollout restart deploy/otel-collector   # the collector reads the key when it starts
  ```

- Each service is its own dataset, named by `service.name`; `OTEL_RESOURCE_ATTRIBUTES` adds the namespace, deployment and pod.
- Export is off with `DEMOCO_LOCAL=1` (the tests and `scripts/run-local.sh`) unless `DEMOCO_EXPORT=1` is also set, with the `OTEL_EXPORTER_OTLP_*` variables.
- Refinery (`k8s/refinery.yaml`) decides once per trace, about 15 s after the trace's root span arrives. Its rules keep every trace with an error, a 499 or 5xx, a chat outcome other than `ok`, a chat slower than 15 s, queue work that was retried, dead-lettered, held or slower than 5 s, a whale's request, and every chat; they sample background jobs 1 in 20 and the rest about 1 in 10. Each kept span carries its sample rate (Honeycomb weights counts by it) and `meta.refinery.reason`, the rule that kept it. A rules change needs `kubectl -n democo rollout restart deploy/refinery`.
- The collector reports on itself (spans accepted, sent, refused; queue size) to the Honeycomb dataset `metrics`, `service.name = otel-collector`, every 30 s.
- nginx proxies `/otlp/` to the collector, for telemetry from the browser (the web app sends none yet).
- To send straight to Honeycomb without the collector (for example from `scripts/run-local.sh`), set `OTEL_EXPORTER_OTLP_ENDPOINT=https://api.honeycomb.io` and `OTEL_EXPORTER_OTLP_HEADERS=x-honeycomb-team=<key>`.

## The model

No model provider is called. `model.py` `create()` has the request and response shape of the Anthropic Messages API, and `agents/policies.py` decides what the "model" answers from the message and the tool results. The agent loop, the tool calls, the specialists and every back-end request are real, and a model call takes as long as on a real provider. Token counts are computed from the real history, so a long conversation costs more.

## Checks

```sh
cd services
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
DEMOCO_LOCAL=1 .venv/bin/python -m pytest tests -q
```
