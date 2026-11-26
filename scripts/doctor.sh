#!/usr/bin/env bash
# Local checks on a DEPLOYED VPS. This does not prove reachability from outside.
set -Eeuo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
errors=0
ok() { printf '[PASS] %s\n' "$*"; }
bad() { printf '[FAIL] %s\n' "$*"; errors=$((errors+1)); }
warn() { printf '[WARN] %s\n' "$*"; }
[[ -f state/settings.json && -f state/xray.json && -f state/mita.json ]] || { bad 'Missing generated state; install first'; exit 1; }
for f in state/settings.json state/xray.json state/mita.json state/clients/mieru-client.json; do
  python3 -m json.tool "$f" >/dev/null && ok "Valid JSON: $f" || bad "Invalid JSON: $f"
done
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  bad 'Docker Engine / Compose unavailable'
  exit 1
fi
docker compose config --quiet && ok 'Compose configuration valid' || bad 'Compose invalid'
for svc in xray mieru; do
  cid="$(docker compose ps -q "$svc" 2>/dev/null || true)"
  if [[ -n "$cid" && "$(docker inspect -f '{{.State.Running}}' "$cid" 2>/dev/null || true)" == 'true' ]]; then
    ok "Container $svc running"
  else
    bad "Container $svc not running"
  fi
done
if grep -q '^COMPOSE_PROFILES=naive$' .env; then
  [[ -r state/Caddyfile ]] && ok 'Generated Naive Caddyfile present' || bad 'Missing Naive Caddyfile'
  cid="$(docker compose ps -q naive 2>/dev/null || true)"
  if [[ -n "$cid" && "$(docker inspect -f '{{.State.Running}}' "$cid" 2>/dev/null || true)" == 'true' ]]; then
    ok 'Naive Caddy container running'
  else
    bad 'Naive Caddy container not running'
  fi
  if docker compose run --rm --no-deps naive caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
    ok 'Naive Caddyfile parses'
  else
    bad 'Naive Caddyfile invalid'
  fi
  warn 'Certificate issuance and end-to-end Naive HTTPS proxy NOT proven by Caddyfile validation'
fi
if docker compose run --rm --no-deps xray run -test -config /usr/local/etc/xray/config.json >/dev/null 2>&1; then
  ok 'Xray parses REALITY config'
else
  bad 'Xray config validation failed (see docker compose logs xray)'
fi
if docker compose exec -T xray xray api statsquery --server=127.0.0.1:10085 -pattern 'user>>>' >/dev/null 2>&1; then
  ok 'Xray per-user statistics API reachable inside the container'
else
  bad 'Xray statistics API unavailable'
fi
if systemctl is-active --quiet portable-vpn-usage.timer; then
  ok 'Periodic usage collector active'
else
  warn 'Usage timer not active: sudo bash scripts/install-usage-timer.sh'
fi
if python3 - <<'PY'
import json, socket
from pathlib import Path
settings = json.loads(Path('state/settings.json').read_text())
for label, key in [('Xray', 'xray_port'), ('Mieru', 'mieru_port')]:
    port = int(settings[key])
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=3):
            print(f'[PASS] {label}: local TCP {port} accepted')
    except OSError as exc:
        print(f'[FAIL] {label}: local TCP {port} failed: {exc}')
        raise SystemExit(2)
PY
then
  ok 'Local published TCP ports respond'
else
  bad 'Local listener test failed'
fi
echo 'External firewall, filtering, and actual proxy traffic must be checked from the CLIENT network.'
[[ "$errors" == 0 ]] && echo 'Doctor: local checks OK' || { echo "Doctor: $errors failed checks"; exit 1; }
