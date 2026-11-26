#!/usr/bin/env bash
set -Eeuo pipefail
[[ "$EUID" -eq 0 ]] || { echo 'Run as root' >&2; exit 1; }
project="$(dirname "$(dirname "$(readlink -f "$0")")")"
# Executed every minute after boot and while the VPN is running.
cat > /etc/systemd/system/portable-vpn-usage.service <<EOF
[Unit]
Description=Collect per-user Xray traffic counters into persistent SQLite
After=docker.service
Requires=docker.service
[Service]
Type=oneshot
WorkingDirectory=$project
ExecStart=/usr/bin/python3 $project/scripts/usage.py collect
User=root
NoNewPrivileges=true
EOF
cat > /etc/systemd/system/portable-vpn-usage.timer <<'EOF'
[Unit]
Description=Collect portable VPN usage every minute
[Timer]
OnBootSec=60s
OnUnitActiveSec=60s
AccuracySec=5s
Persistent=true
Unit=portable-vpn-usage.service
[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now portable-vpn-usage.timer
printf 'Usage sampling enabled: portable-vpn-usage.timer\n'
