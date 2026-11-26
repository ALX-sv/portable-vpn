#!/usr/bin/env python3
"""Readiness checks before deploying Portable VPN on a new Ubuntu VPS.

Checks the hosting environment and outgoing paths. It CANNOT confirm incoming
connectivity from a Russian ISP or that REALITY/Mieru handshakes will succeed.
"""
import argparse
import json
import os
import platform
import shutil
import socket
import ssl
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def check_port(port):
    if not 80 <= port <= 65535:
        raise ValueError('port must be between 80 and 65535')
    if port in (22,):
        raise ValueError('do not use the SSH port')
    return port


def ipv4_lookup(host):
    return sorted({v[4][0] for v in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)})


def tls13(host, port=443):
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    with socket.create_connection((host, port), timeout=7) as sock:
        with context.wrap_socket(sock, server_hostname=host) as tls:
            return tls.version()


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(('0.0.0.0', port))
            return True
        except OSError:
            return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', help='IPv4 or hostname of VPS endpoint')
    parser.add_argument('--sni', help='REALITY target domain')
    parser.add_argument('--xray-port', type=int, default=443)
    parser.add_argument('--mieru-port', type=int, default=10443)
    parser.add_argument('--naive-domain', help='Optional HTTPS/ACME DNS name for NaiveProxy')
    parser.add_argument('--naive-port', type=int, default=8443)
    parser.add_argument('--from-state', action='store_true', help='Read existing state/settings.json')
    parser.add_argument('--skip-ports', action='store_true', help='Reinstall: the current stack owns ports')
    parser.add_argument('--offline', action='store_true', help='Only OS and local resource checks')
    args = parser.parse_args()
    if args.from_state:
        try:
            state = json.loads((ROOT / 'state/settings.json').read_text())
        except (OSError, ValueError) as exc:
            parser.error(f'Cannot load settings: {exc}')
        args.host, args.sni = state['host'], state['sni']
        args.xray_port, args.mieru_port = state['xray_port'], state['mieru_port']
        args.naive_domain = args.naive_domain or state.get('naive_domain')
        args.naive_port = state.get('naive_port', 8443)

    errors, warnings = [], []

    def report(kind, msg):
        print(f'[{kind}] {msg}', flush=True)
        if kind == 'FAIL':
            errors.append(msg)
        if kind == 'WARN':
            warnings.append(msg)

    try:
        check_port(args.xray_port)
        check_port(args.mieru_port)
        if args.mieru_port < 1025:
            raise ValueError('Mieru TCP port must be >= 1025')
        if args.xray_port == args.mieru_port:
            raise ValueError('Xray and Mieru cannot share TCP port')
        if args.naive_domain:
            check_port(args.naive_port)
            if args.naive_port < 1025 or len({args.xray_port,args.mieru_port,args.naive_port,80}) != 4:
                raise ValueError('Naive port conflicts with Xray/Mieru/ACME port 80')
        report('PASS', f'Public TCP ports {args.xray_port} and {args.mieru_port}' +
               (f'; Naive {args.naive_port}, ACME HTTP 80' if args.naive_domain else '') + ' configured')
    except ValueError as exc:
        report('FAIL', str(exc))

    if args.naive_domain and not args.offline:
        try:
            from ipaddress import ip_address
            if str(ip_address(args.naive_domain)):
                report('FAIL','NaiveProxy needs DNS hostname, not an IP address')
        except ValueError:
            try:
                domain_ips = set(ipv4_lookup(args.naive_domain))
                host_ips = set(ipv4_lookup(args.host)) if args.host else set()
                if host_ips and domain_ips.isdisjoint(host_ips):
                    report('FAIL', f'Naive DNS A mismatch: {args.naive_domain} resolves to {sorted(domain_ips)}, not {sorted(host_ips)}')
                else:
                    report('PASS', f'Naive DNS A -> {sorted(domain_ips)}')
            except OSError as exc:
                report('FAIL', f'Naive DNS A cannot be resolved: {exc}')

    if sys.version_info < (3, 9):
        report('FAIL', f'Python 3.9+ required; got {sys.version.split()[0]}')
    else:
        report('PASS', f'Python {sys.version.split()[0]}')

    os_release = {}
    try:
        for line in Path('/etc/os-release').read_text().splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                os_release[k] = v.strip('"')
    except OSError:
        pass
    if os_release.get('ID') == 'ubuntu' and os_release.get('VERSION_ID') in ('22.04', '24.04'):
        report('PASS', f'Ubuntu {os_release["VERSION_ID"]}')
    else:
        report('FAIL', 'This installer supports Ubuntu 22.04/24.04 only')

    arch = platform.machine()
    if arch in ('x86_64', 'aarch64'):
        report('PASS', f'Architecture {arch}')
    else:
        report('FAIL', f'Unsupported architecture: {arch}')

    try:
        meminfo = Path('/proc/meminfo').read_text()
        mem_kib = int(next(l.split()[1] for l in meminfo.splitlines() if l.startswith('MemTotal:')))
        if mem_kib < 768 * 1024:
            report('FAIL', 'Less than 768 MiB RAM; likely insufficient for Go build')
        elif mem_kib < 2 * 1024 * 1024:
            report('WARN', 'Less than 2 GiB RAM; Go build might require swap')
        else:
            report('PASS', f'RAM {mem_kib // 1024} MiB')
    except (OSError, ValueError, StopIteration):
        report('WARN', 'Could not inspect RAM')

    disk = shutil.disk_usage(ROOT)
    if disk.free < 2 * 1024**3:
        report('FAIL', f'Only {disk.free / 1024**3:.1f} GiB free; need at least 2 GiB')
    else:
        report('PASS', f'Free disk {disk.free / 1024**3:.1f} GiB')

    if not args.skip_ports and os.geteuid() == 0:
        for port in (args.xray_port, args.mieru_port, *((80,args.naive_port) if args.naive_domain else ())) :
            if port_free(port):
                report('PASS', f'TCP {port} free on local VPS')
            else:
                report('FAIL', f'TCP {port} occupied on VPS; Docker cannot bind it')
    elif not args.skip_ports:
        report('WARN', 'Port bind test skipped (run with sudo for privileged ports)')

    if not args.offline:
        if not args.host or not args.sni:
            report('FAIL', 'Supply --host and --sni (or --from-state)')
        else:
            for hostname, purpose in ((args.sni, 'REALITY SNI'),
                                      ('github.com', 'GitHub source build'),
                                      ('download.docker.com', 'Docker installer'),
                                      ('ghcr.io', 'Xray container registry')):
                try:
                    ip = ipv4_lookup(hostname)
                    if not ip:
                        raise OSError('No IPv4 address returned')
                    report('PASS', f'{purpose} DNS A: {ip[0]}')
                except (OSError, socket.gaierror) as exc:
                    report('FAIL', f'{purpose} DNS failed: {exc}')
            try:
                ip = ipv4_lookup(args.host)
                report('PASS', f'Endpoint {args.host} resolves to {ip[0]}')
            except (OSError, socket.gaierror) as exc:
                report('FAIL', f'Endpoint resolution failed: {exc}')
            for hostname, purpose in ((args.sni, 'REALITY SNI'),
                                      ('github.com', 'GitHub'),
                                      ('download.docker.com', 'Docker downloads'),
                                      ('ghcr.io', 'GHCR registry')):
                try:
                    version = tls13(hostname)
                    report('PASS', f'{purpose} outbound TCP 443/TLS: {version}')
                except (OSError, ssl.SSLError) as exc:
                    report('FAIL', f'{purpose} outbound TLS failed: {exc}')

    print('\nIMPORTANT: these checks cannot prove that TCP ports are reachable from your ISP.')
    print('IMPORTANT: test real VLESS, Mieru, and (if enabled) Naive sessions from the client network.')
    print(f'Result: {len(errors)} blockers, {len(warnings)} warnings')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
