#!/usr/bin/env bash
# Install one independent Portable VPN instance on a fresh Ubuntu VPS.
# Run from extracted project directory: sudo bash install.sh [--host IP] [--name NAME] [--sni DNS]
set -Eeuo pipefail
umask 077
cd "$(dirname "$(readlink -f "$0")")"

fatal() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
info() { printf '\n==> %s\n' "$*"; }

[[ "${EUID}" -eq 0 ]] || fatal "Run as root: sudo bash install.sh"
[[ -r /etc/os-release ]] || fatal "Cannot identify operating system."
# shellcheck disable=SC1091
. /etc/os-release
[[ "$ID" == "ubuntu" && ( "$VERSION_ID" == "22.04" || "$VERSION_ID" == "24.04" ) ]] \
  || fatal "Supported: fresh Ubuntu 22.04 or 24.04. Found: ${PRETTY_NAME:-unknown}."
command -v apt-get >/dev/null || fatal "apt-get not found"

HOST=""; NAME=""; SNI=""; TARGET=""; XRAY_PORT="443"; MIERU_PORT="10443"; RESTORE=""; NAIVE_DOMAIN=""; NAIVE_PORT="8443"; YES=0
usage() {
  cat <<'HELP'
Portable VPN installer (one Ubuntu VPS per independent owner).
  sudo bash install.sh
  sudo bash install.sh --host 203.0.113.25 --name friend_ivan --sni www.microsoft.com --yes
  sudo bash install.sh --host vpn.example.org --name friend_ivan
  sudo bash install.sh --restore ./backup.tgz.age --host NEW_IP --yes
Options:
  --host HOST         Public IPv4 or DNS A record (autodetected if empty)
  --name NAME         Identifier used on exported client profiles (default: portable)
  --sni DOMAIN        REALITY TLS 1.3 SNI (default: www.microsoft.com)
  --target HOST:443   Advanced override for REALITY target
  --xray-port N       Public port for REALITY (default: 443)
  --mieru-port N      Public port for Mieru TCP (default: 10443)
  --naive-domain FQDN  Enable NaiveProxy HTTPS (requires DNS A -> VPS and TCP 80 open)
  --naive-port N      NaiveProxy external TLS port (default 8443)
  --restore FILE.age  Restore existing credentials from encrypted backup instead of generating new ones
  --yes               Use defaults without interactive questions
  -h, --help          Show help
No firewall policy or SSH setting is modified by this script.
HELP
}
while (( $# )); do
  case "$1" in
    --host|--name|--sni|--target|--xray-port|--mieru-port|--naive-domain|--naive-port|--restore)
      (( $# >= 2 )) || fatal "Missing value for $1"
      case "$1" in
        --host) HOST="$2";;
        --name) NAME="$2";;
        --sni) SNI="$2";;
        --target) TARGET="$2";;
        --xray-port) XRAY_PORT="$2";;
        --mieru-port) MIERU_PORT="$2";;
        --naive-domain) NAIVE_DOMAIN="$2";;
        --naive-port) NAIVE_PORT="$2";;
        --restore) RESTORE="$2";;
      esac
      shift 2;;
    --yes) YES=1; shift;;
    -h|--help) usage; exit 0;;
    *) fatal "Unknown argument: $1";;
  esac
done

info "Installing system dependencies (without changing firewall/SSH)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl python3 openssl age >/dev/null

if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  info "Installing official Docker Engine + Compose plugin via Docker's apt repository"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL --retry 3 https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
  apt-get update -qq
  apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
fi
systemctl enable --now docker >/dev/null || fatal "Docker service could not be started."
docker compose version >/dev/null || fatal "Docker Compose plugin unavailable."

if [[ -f state/settings.json ]]; then
  [[ -z "$RESTORE" ]] || fatal "Already initialized: refusing to overwrite old credentials with restore."
  info "Existing server installation detected; keys and credentials will NOT be regenerated"
  [[ -z "$NAME" && -z "$SNI" && -z "$TARGET" && -z "$NAIVE_DOMAIN" ]] || fatal "Existing installation: name/SNI/target cannot change via install. Existing configuration left untouched."
  if [[ -n "$HOST" ]]; then
    python3 scripts/vpnctl.py set-host --host "$HOST"
  else
    python3 scripts/vpnctl.py render
  fi
else
  NAME="${NAME:-portable}"
  SNI="${SNI:-www.microsoft.com}"
  if [[ -z "$HOST" ]]; then
    info "Detecting public IPv4 of this VPS"
    HOST="$(curl -fsS4 --retry 2 --connect-timeout 5 --max-time 12 https://api.ipify.org)" \
      || fatal "Public IPv4 discovery failed. Re-run with --host YOUR_SERVER_IP"
  fi
  if [[ -n "$RESTORE" ]]; then
    [[ -z "$TARGET" && -z "$NAIVE_DOMAIN" && "$XRAY_PORT" == "443" && "$MIERU_PORT" == "10443" ]] \
      || fatal "When restoring, ports/target come from encrypted backup; do not override."
    [[ -f "$RESTORE" ]] || fatal "Encrypted backup not found: $RESTORE"
    [[ -t 0 ]] || fatal "Restoring an age passphrase backup requires an interactive SSH terminal."
    info "Restoring existing credentials; no new UUID or private key will be generated"
    tmpdir="$(mktemp -d)"
    trap 'rm -rf "$tmpdir"' EXIT
    age -d -o "$tmpdir/secrets.tgz" "$RESTORE"
    python3 scripts/vpnctl.py restore --file "$tmpdir/secrets.tgz" --host "$HOST"
    info "Preflight restored VPN settings before starting Docker"
    python3 scripts/preflight.py --from-state
    rm -rf "$tmpdir"
    trap - EXIT
  else
    if [[ "$YES" != "1" && -t 0 ]]; then
      printf '\nPress Enter to keep a suggested value.\n'
      read -r -p "VPS label [${NAME}]: " answer && NAME="${answer:-$NAME}"
      read -r -p "Public IPv4 or DNS A record [${HOST}]: " answer && HOST="${answer:-$HOST}"
      read -r -p "REALITY SNI [${SNI}]: " answer && SNI="${answer:-$SNI}"
    fi
    [[ -n "$HOST" && -n "$SNI" ]] || fatal "Missing --host or --sni"
    info "Preflight: OS, free ports, DNS, outgoing HTTPS and REALITY target"
    preflight_args=(--host "$HOST" --sni "$SNI" --xray-port "$XRAY_PORT" --mieru-port "$MIERU_PORT" --naive-port "$NAIVE_PORT")
    [[ -z "$NAIVE_DOMAIN" ]] || preflight_args+=(--naive-domain "$NAIVE_DOMAIN")
    python3 scripts/preflight.py "${preflight_args[@]}"
    info "Creating unique credentials for this VPS (not shared with any other installation)"
    args=(init --host "$HOST" --sni "$SNI" --name "$NAME" --xray-port "$XRAY_PORT" --mieru-port "$MIERU_PORT" --naive-port "$NAIVE_PORT")
    [[ -z "$NAIVE_DOMAIN" ]] || args+=(--naive-domain "$NAIVE_DOMAIN")
    [[ -z "$TARGET" ]] || args+=(--target "$TARGET")
    python3 scripts/vpnctl.py "${args[@]}"
  fi
fi

info "Validating Docker Compose and launching services"
docker compose config --quiet
# Ensure new stats/user settings are actually loaded when upgrading a v3 container.
# Best effort sample before restarting an already monitored v4 installation.
if [[ -f state/xray.json ]] && docker compose ps -q xray 2>/dev/null | grep -q .; then
  if docker compose exec -T xray xray api statsquery --server=127.0.0.1:10085 -pattern 'user>>>' >/dev/null 2>&1; then
    python3 scripts/usage.py collect || fatal 'Refusing to restart: cannot persist current traffic stats.'
  else
    info 'Existing v3 Xray had no statistics API; its earlier traffic is unavailable.'
  fi
fi
docker compose up -d --build --force-recreate
# Syntax check is independent of the daemon's running status.
docker compose run --rm --no-deps xray run -test -config /usr/local/etc/xray/config.json
sleep 2
for svc in xray mieru; do
  cid="$(docker compose ps -q "$svc")"
  [[ -n "$cid" ]] || fatal "$svc container missing: inspect docker compose logs"
  [[ "$(docker inspect --format '{{.State.Running}}' "$cid")" == 'true' ]] \
    || fatal "$svc did not stay running: inspect docker compose logs"
done
if grep -q '^COMPOSE_PROFILES=naive$' .env; then
  cid="$(docker compose ps -q naive)"
  [[ -n "$cid" && "$(docker inspect --format '{{.State.Running}}' "$cid")" == 'true' ]] \
    || fatal 'Naive Caddy container did not stay running; inspect docker compose logs naive'
  docker compose exec -T naive caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
  info 'Naive Caddy started. ACME issuance still requires valid DNS and external TCP 80 access.'
fi
docker compose ps
info "Enabling local per-user traffic collection (systemd timer)"
bash scripts/install-usage-timer.sh
info "Running local post-install diagnostics"
bash scripts/doctor.sh

cat <<'DONE'

Deployment step finished. Next checks:
  sudo bash vpn.sh status
  sudo bash vpn.sh doctor
  sudo bash vpn.sh logs
  sudo bash vpn.sh clients     # prints a SECRET VLESS link; do not paste publicly
  sudo bash vpn.sh user add alice  # separate VLESS + Mieru credentials
  sudo bash vpn.sh usage      # per-user Xray counters + Mieru rolling windows
  sudo bash vpn.sh backup      # encrypted backup: copy .age file to a safe place OFF the VPS

Also ensure TCP 443 and 10443; for Naive, TCP 80 and 8443 are allowed in your VPS provider's firewall.
The installer deliberately does NOT modify firewall or SSH to avoid locking you out.
A running container alone does not prove connectivity from a specific client network.
DONE
