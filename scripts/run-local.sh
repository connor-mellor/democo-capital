#!/usr/bin/env bash
# Run every service of the demo on this machine, for development (ports: services/democo/config.py).
# It needs a Postgres at DATABASE_URL (default postgresql://democo:democo@127.0.0.1:5432/democo) that `python -m democo.seed` has filled.
# Nothing is exported to Honeycomb: DEMOCO_LOCAL=1 without DEMOCO_EXPORT=1 turns the exporters off.
set -u
cd "$(dirname "$0")/../services"
export DEMOCO_LOCAL=1
unset DEMOCO_EXPORT
PY=${PY:-.venv/bin/python}
trap 'kill 0' EXIT
for s in $($PY -c "from democo import config; print(' '.join(config.SERVICES))"); do
  $PY -m democo.run "$s" 2>&1 | sed -u "s/^/[$s] /" &
done
if [ "${WITH_LOADGEN:-0}" = 1 ]; then
  DEMOCO_API_URL=http://127.0.0.1:9000 $PY -m democo.loadgen 2>&1 | sed -u "s/^/[loadgen] /" &
fi
wait
