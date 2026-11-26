#!/usr/bin/env bash
# Per-user management; local SSH only, never exposes an admin API publicly.
set -Eeuo pipefail
umask 077
cd "$(dirname "$(readlink -f "$0")")"
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[[ "$EUID" -eq 0 ]] || fail 'Run with sudo: sudo bash vpn.sh COMMAND'

usage() {
  cat <<'HELP'
Portable VPN manager v5
  sudo bash vpn.sh naive enable DOMAIN  Enable NaiveProxy on a configured domain (TCP 80, 8443)
  sudo bash vpn.sh user add NAME        Give family member / friend an independent account
  sudo bash vpn.sh user disable NAME    Revoke just this person's access
  sudo bash vpn.sh user enable NAME     Restore access with same credentials
  sudo bash vpn.sh user list            List people and account status
  sudo bash vpn.sh user show NAME       Print secret VLESS link and file paths
  sudo bash vpn.sh usage                Per-user cumulative Xray + Mieru rolling windows
  sudo bash vpn.sh usage-day YYYY-MM-DD UTC daily Xray traffic report
  sudo bash vpn.sh usage-month YYYY-MM  UTC monthly Xray traffic report
  sudo bash vpn.sh collect              Collect Xray counters now
  sudo bash vpn.sh status               Docker container status
  sudo bash vpn.sh doctor               Validate local deployment
  sudo bash vpn.sh logs                 Recent container logs
  sudo bash vpn.sh clients              Old owner profile shortcut
  sudo bash vpn.sh migrate NEW_IP       Preserve all user keys, change endpoint
  sudo bash vpn.sh backup [FILE.age]    Encrypted backup of keys + SQLite history
  sudo bash vpn.sh restore FILE.age IP  Restore to a new VPS
  sudo bash vpn.sh restart              Restart services without changing keys
  sudo bash vpn.sh stop|start
HELP
}

is_running() {
  local cid
  cid="$(docker compose ps -q xray 2>/dev/null || true)"
  [[ -n "$cid" && "$(docker inspect --format '{{.State.Running}}' "$cid" 2>/dev/null || true)" == 'true' ]]
}

# A configuration restart resets Xray's in-memory counters. Collect first or
# refuse the change; this makes the usual path safe against silently losing data.
collect_if_running() {
  if is_running; then
    # v3 ran without the Stats API, so earlier traffic was never counted.
    if [[ -f state/xray.json ]] && ! grep -q '"StatsService"' state/xray.json; then
      echo 'WARN: legacy configuration had no Xray usage accounting. Earlier traffic cannot be recovered.' >&2
      return
    fi
    python3 scripts/usage.py collect || fail 'Refusing to restart Xray: traffic snapshot failed.'
  fi
}

apply_users() {
  collect_if_running
  python3 scripts/vpnctl.py user "$1" "$2"
  if command -v docker >/dev/null && docker compose ps -q xray | grep -q .; then
    docker compose run --rm --no-deps xray run -test -config /usr/local/etc/xray/config.json
    docker compose up -d --build --force-recreate xray mieru
    if grep -q ^COMPOSE_PROFILES=naive$ .env; then docker compose up -d --build --force-recreate naive; fi
    python3 scripts/usage.py collect
  else
    echo 'Docker not running: rendered credentials; start services before sharing the link.'
  fi
}

(( $# > 0 )) || { usage; exit 0; }
command="$1"; shift
case "$command" in
  naive)
    (( $# == 2 && "$1" == "enable" )) || fail 'Usage: vpn.sh naive enable DOMAIN'
    [[ -f state/settings.json ]] || fail 'Install the server first'
    python3 scripts/preflight.py --from-state --naive-domain "$2" --naive-port 8443 --skip-ports
    collect_if_running
    python3 scripts/vpnctl.py naive-enable --domain "$2"
    docker compose build naive
    docker compose run --rm --no-deps naive caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
    docker compose up -d naive
    echo 'Naive started; check docker logs and TLS certificate issuance.' ;;
  user)
    (( $# >= 1 )) || fail 'Usage: vpn.sh user add|disable|enable|list|show [NAME]'
    action="$1"; shift
    case "$action" in
      add|disable|enable)
        (( $# == 1 )) || fail "Usage: vpn.sh user $action NAME"
        apply_users "$action" "$1" ;;
      list)
        (( $# == 0 )) || fail 'Usage: vpn.sh user list'
        python3 scripts/vpnctl.py users ;;
      show)
        (( $# == 1 )) || fail 'Usage: vpn.sh user show NAME'
        python3 scripts/vpnctl.py show "$1" ;;
      *) fail 'Unknown user action' ;;
    esac ;;
  usage)
    python3 scripts/usage.py report ;;
  usage-day)
    (( $# == 1 )) || fail 'Usage: vpn.sh usage-day YYYY-MM-DD'
    python3 scripts/usage.py day "$1" ;;
  usage-month)
    (( $# == 1 )) || fail 'Usage: vpn.sh usage-month YYYY-MM'
    python3 scripts/usage.py month "$1" ;;
  collect)
    python3 scripts/usage.py collect ;;
  status)
    docker compose ps ;;
  doctor)
    bash scripts/doctor.sh ;;
  logs)
    docker compose logs --tail=70 xray mieru naive ;;
  clients)
    python3 scripts/vpnctl.py show owner ;;
  migrate)
    (( $# == 1 )) || fail 'Usage: vpn.sh migrate NEW_IP'
    collect_if_running
    python3 scripts/vpnctl.py set-host --host "$1"
    docker compose up -d --build --force-recreate xray mieru
    if grep -q ^COMPOSE_PROFILES=naive$ .env; then docker compose up -d --build --force-recreate naive; fi
    echo 'Endpoint updated; send new link from vpn.sh user show NAME or edit DNS.' ;;
  backup)
    (( $# <= 1 )) || fail 'Usage: vpn.sh backup [OUTPUT.age]'
    command -v age >/dev/null || fail 'Install age: apt-get install -y age'
    [[ -t 0 ]] || fail 'Run in interactive SSH session for passphrase encryption'
    collect_if_running
    mkdir -p backups
    outfile="${1:-./backups/credentials-$(date -u +%Y%m%dT%H%M%SZ).tgz.age}"
    [[ ! -e "$outfile" ]] || fail 'Backup already exists'
    tmpdir="$(mktemp -d)"; trap 'rm -rf "$tmpdir"' EXIT
    python3 scripts/vpnctl.py backup --output "$tmpdir/secrets.tgz"
    age -p -o "$outfile" "$tmpdir/secrets.tgz"
    chmod 600 "$outfile"
    echo "Encrypted backup ready: $(readlink -f "$outfile")"
    echo 'Store OFF the VPS. Includes per-user credentials and VLESS usage database.' ;;
  restore)
    (( $# == 2 )) || fail 'Usage: vpn.sh restore FILE.age NEW_IP'
    [[ ! -e state/settings.json ]] || fail 'Restore requires an uninitialized copy'
    [[ -t 0 ]] || fail 'Decrypt from interactive SSH session'
    command -v age >/dev/null || fail 'Install age package first'
    [[ -f "$1" ]] || fail 'Backup file not found'
    tmpdir="$(mktemp -d)"; trap 'rm -rf "$tmpdir"' EXIT
    age -d -o "$tmpdir/secrets.tgz" "$1"
    python3 scripts/vpnctl.py restore --file "$tmpdir/secrets.tgz" --host "$2"
    docker compose config --quiet
    docker compose up -d --build
    bash scripts/install-usage-timer.sh
    bash scripts/doctor.sh ;;
  restart)
    collect_if_running
    docker compose up -d --build --force-recreate ;;
  stop)
    collect_if_running
    docker compose stop ;;
  start)
    docker compose up -d ;;
  help|-h|--help)
    usage ;;
  *) fail "Unknown command: $command" ;;
esac
