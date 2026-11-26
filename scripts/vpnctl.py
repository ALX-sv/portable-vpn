#!/usr/bin/env python3
"""Portable VPN: independent VLESS, Mieru, and Naive credentials per user.

No third-party Python modules. All secrets live in state/ (gitignored).
"""
import argparse
import base64
import copy
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import subprocess
import tarfile
import tempfile
import uuid
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / 'state'
CONFIG = STATE / 'settings.json'
PORTS = ROOT / '.env'
XRAY_PORT_INNER = 1443
MIERU_PORT_INNER = 10443
XRAY_STATS_PORT = 10085


def fail(message):
    raise SystemExit(f'ERROR: {message}')


def host_ok(host):
    try:
        ip = ipaddress.ip_address(host)
        if ip.version != 4:
            fail('This version supports IPv4 endpoints only.')
        return host
    except ValueError:
        pass
    if len(host) > 253 or not re.fullmatch(
        r'(?i)(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+', host
    ):
        fail(f'Invalid hostname or IPv4: {host}')
    return host.lower()


def name_ok(name):
    if not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}', name):
        fail('Name must be 1..32 ASCII letters, digits, underscores or hyphens.')
    return name.lower()


def sni_ok(sni):
    host_ok(sni)
    try:
        ipaddress.ip_address(sni)
    except ValueError:
        return sni.lower()
    fail('REALITY SNI must be a TLS 1.3 DNS name, not an IP.')


def port_ok(port):
    if not 80 <= int(port) <= 65535:
        fail('Public port must be 80..65535.')
    return int(port)


def keypair():
    try:
        priv_der = subprocess.run(['openssl', 'genpkey', '-algorithm', 'X25519', '-outform', 'DER'],
                                  capture_output=True, check=True).stdout
        pub_der = subprocess.run(['openssl', 'pkey', '-inform', 'DER', '-pubout', '-outform', 'DER'],
                                 input=priv_der, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        fail('OpenSSL X25519 generation failed.')
    if not (priv_der.startswith(bytes.fromhex('302e020100300506032b656e04220420')) and len(priv_der) == 48 and
            pub_der.startswith(bytes.fromhex('302a300506032b656e032100')) and len(pub_der) == 44):
        fail('Unexpected OpenSSL X25519 encoding.')
    f = lambda b: base64.urlsafe_b64encode(b).decode().rstrip('=')
    return f(priv_der[-32:]), f(pub_der[-32:])


def safe_state():
    STATE.mkdir(mode=0o700, exist_ok=True)
    STATE.chmod(0o700)
    (STATE / 'clients').mkdir(mode=0o700, exist_ok=True)
    (STATE / 'clients').chmod(0o700)


def write_text(path, text, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.pending-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def new_user(name, *, user_uuid=None, mieru_password=None):
    return {'name': name_ok(name), 'uuid': user_uuid or str(uuid.uuid4()),
            'mieru_password': mieru_password or secrets.token_urlsafe(32),
            'naive_password': secrets.token_urlsafe(32), 'enabled': True}


def upgraded(c):
    """Read v3 credentials without regenerating them; convert only on save."""
    c = copy.deepcopy(c)
    if 'users' not in c:
        if not all(k in c for k in ('uuid', 'mieru_username', 'mieru_password')):
            fail('Missing legacy user credentials')
        c['users'] = [new_user(c['mieru_username'], user_uuid=c['uuid'],
                               mieru_password=c['mieru_password'])]
        for k in ('uuid', 'mieru_username', 'mieru_password'):
            del c[k]
    c.setdefault('naive_domain', None)
    c.setdefault('naive_port', 8443)
    for u in c['users']:
        u.setdefault('naive_password', secrets.token_urlsafe(32))
    return c


def check_settings(c):
    for k in ('name', 'host', 'sni', 'target', 'private_key', 'public_key', 'short_id',
              'xray_port', 'mieru_port', 'users'):
        if k not in c:
            fail(f'Missing setting: {k}')
    name_ok(c['name']); host_ok(c['host']); sni_ok(c['sni'])
    if not re.fullmatch(r'(?i)[a-z0-9.-]+:[0-9]{1,5}', c['target']):
        fail('Invalid REALITY target')
    for k in ('private_key', 'public_key'):
        if len(base64.urlsafe_b64decode(c[k] + '==')) != 32:
            fail(f'Invalid {k}')
    if not re.fullmatch('[a-f0-9]{16}', c['short_id']):
        fail('Invalid REALITY short_id')
    if port_ok(c['xray_port']) == port_ok(c['mieru_port']):
        fail('Xray and Mieru public TCP ports must differ')
    if c['mieru_port'] < 1025:
        fail('Mieru public port must be >=1025')
    if c.get('naive_domain'):
        sni_ok(c['naive_domain'])
        if port_ok(c.get('naive_port', 8443)) in (80, c['xray_port'], c['mieru_port']):
            fail('Naive TCP port conflicts with another service / ACME HTTP-01 port 80')
        if c.get('naive_port', 8443) < 1025:
            fail('Naive TCP port must be >=1025')
        if 80 in (c['xray_port'], c['mieru_port']):
            fail('Port 80 is reserved for Naive ACME HTTP-01')
    if not isinstance(c['users'], list) or not c['users']:
        fail('Expected at least one user')
    names, uuids = set(), set()
    for u in c['users']:
        user = name_ok(u['name'])
        if user in names:
            fail('Duplicate user name')
        names.add(user)
        uid = str(uuid.UUID(u['uuid']))
        if uid in uuids:
            fail('Duplicate VLESS UUID')
        uuids.add(uid)
        if not isinstance(u['enabled'], bool) or not isinstance(u['mieru_password'], str) or not u['mieru_password'] or not isinstance(u['naive_password'], str) or not u['naive_password']:
            fail(f'Invalid user credentials: {user}')


def load_settings():
    if not CONFIG.exists():
        fail('Missing state/settings.json. Run init or restore first.')
    c = upgraded(json.loads(CONFIG.read_text(encoding='utf-8')))
    check_settings(c)
    return c


def save_settings(c):
    check_settings(c)
    safe_state()
    write_text(CONFIG, json.dumps(c, ensure_ascii=False, indent=2) + '\n')


def user_email(u):
    # Identity label for Xray statistics, not an actual email address.
    return f"{u['name']}@portable.invalid"


def client_files(c, u):
    folder = STATE / 'clients' / u['name']
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    q = lambda value: quote(str(value), safe='')
    label = f"{c['name']}-{u['name']}"
    link = (f"vless://{u['uuid']}@{c['host']}:{c['xray_port']}"
            f"?encryption=none&security=reality&sni={q(c['sni'])}&fp=chrome"
            f"&pbk={q(c['public_key'])}&sid={q(c['short_id'])}"
            f"&type=tcp&flow=xtls-rprx-vision#{q(label)}-REALITY")
    write_text(folder / 'vless.txt', link + '\n')
    server = {'portBindings': [{'port': c['mieru_port'], 'protocol': 'TCP'}]}
    try:
        ipaddress.ip_address(c['host'])
        server['ipAddress'] = c['host']
    except ValueError:
        server['domainName'] = c['host']
    mieru_client = {
        'profiles': [{'profileName': label,
                      'user': {'name': u['name'], 'password': u['mieru_password']},
                      'servers': [server],
                      'multiplexing': {'level': 'MULTIPLEXING_LOW'},
                      'handshakeMode': 'HANDSHAKE_STANDARD'}],
        'activeProfile': label, 'socks5Port': 1080, 'rpcPort': 8964,
        'socks5ListenLAN': False, 'loggingLevel': 'WARN'}
    write_text(folder / 'mieru-client.json', json.dumps(mieru_client, indent=2) + '\n')
    if c.get('naive_domain'):
        naive_url = (f"https://{q(u['name'])}:{q(u['naive_password'])}"
                     f"@{c['naive_domain']}:{c['naive_port']}")
        naive_client = {'listen': 'socks://127.0.0.1:1081', 'proxy': naive_url}
        write_text(folder / 'naive-client.json', json.dumps(naive_client, indent=2) + '\n')
        write_text(folder / 'naive-url.txt', naive_url + '\n')
    # These local SOCKS credentials are NOT part of mihomo: the external Naive
    # executable must already be running on the same Windows machine.
    naive_node = '''  - name: "''' + label + '''-Naive"
    type: socks5
    server: 127.0.0.1
    port: 1081
    udp: false
''' if c.get('naive_domain') else ''
    naive_group_item = f'      - "{label}-Naive"\n' if c.get('naive_domain') else ''
    nodes = f'''# PRIVATE CLIENT PROFILE - contains credentials: NEVER commit this file.
# Naive SOCKS 127.0.0.1:1081 requires the separate Naive client running locally.
# Windows Clash Verge: Rule Mode + System Proxy; TUN is optional.
proxies:
  - name: {json.dumps(label + '-REALITY')}
    type: vless
    server: {json.dumps(c['host'])}
    port: {c['xray_port']}
    uuid: {json.dumps(u['uuid'])}
    tls: true
    servername: {json.dumps(c['sni'])}
    network: tcp
    flow: xtls-rprx-vision
    client-fingerprint: chrome
    reality-opts:
      public-key: {json.dumps(c['public_key'])}
      short-id: {json.dumps(c['short_id'])}
      support-x25519mlkem768: true
  - name: {json.dumps(label + '-Mieru')}
    type: mieru
    server: {json.dumps(c['host'])}
    port: {c['mieru_port']}
    transport: TCP
    udp: true
    username: {json.dumps(u['name'])}
    password: {json.dumps(u['mieru_password'])}
    multiplexing: MULTIPLEXING_LOW
{naive_node}
proxy-groups:
  - name: "PROXY"
    type: select
    proxies:
      - {json.dumps(label + '-REALITY')}
      - {json.dumps(label + '-Mieru')}
{naive_group_item}      - "AUTO"
      - "DIRECT"
  - name: "AUTO"
    type: url-test
    proxies:
      - {json.dumps(label + '-REALITY')}
      - {json.dumps(label + '-Mieru')}
{naive_group_item}    url: "https://cp.cloudflare.com/generate_204"
    interval: 300
rules:
      # Local networks / Radmin VPN
      - IP-CIDR,127.0.0.0/8,DIRECT,no-resolve
      - IP-CIDR,10.0.0.0/8,DIRECT,no-resolve
      - IP-CIDR,172.16.0.0/12,DIRECT,no-resolve
      - IP-CIDR,192.168.0.0/16,DIRECT,no-resolve
      - IP-CIDR,26.0.0.0/8,DIRECT,no-resolve
      # OpenAI / ChatGPT
      - DOMAIN-SUFFIX,chatgpt.com,PROXY
      - DOMAIN-SUFFIX,openai.com,PROXY
      - DOMAIN-SUFFIX,oaistatic.com,PROXY
      - DOMAIN-SUFFIX,oaiusercontent.com,PROXY
      # YouTube
      - DOMAIN-SUFFIX,youtube.com,PROXY
      - DOMAIN-SUFFIX,youtu.be,PROXY
      - DOMAIN-SUFFIX,googlevideo.com,PROXY
      - DOMAIN-SUFFIX,ytimg.com,PROXY
      - DOMAIN-SUFFIX,youtube-nocookie.com,PROXY
      - DOMAIN-SUFFIX,youtubei.googleapis.com,PROXY
      # Discord
      - DOMAIN-SUFFIX,discord.com,PROXY
      - DOMAIN-SUFFIX,discord.gg,PROXY
      - DOMAIN-SUFFIX,discordapp.com,PROXY
      - DOMAIN-SUFFIX,discordapp.net,PROXY
      - DOMAIN-SUFFIX,discordcdn.com,PROXY
      - DOMAIN-SUFFIX,discord.media,PROXY
      # Telegram
      - DOMAIN-SUFFIX,telegram.org,PROXY
      - DOMAIN-SUFFIX,telegram.me,PROXY
      - DOMAIN-SUFFIX,t.me,PROXY
      - DOMAIN-SUFFIX,telesco.pe,PROXY
      - DOMAIN-SUFFIX,telegra.ph,PROXY
      # TikTok
      - DOMAIN-SUFFIX,tiktok.com,PROXY
      - DOMAIN-SUFFIX,tiktokcdn.com,PROXY
      - DOMAIN-SUFFIX,tiktokv.com,PROXY
      - DOMAIN-SUFFIX,byteoversea.com,PROXY
      - DOMAIN-SUFFIX,ibytedtos.com,PROXY
      # Twitch
      - DOMAIN-SUFFIX,twitch.tv,PROXY
      - DOMAIN-SUFFIX,ttvnw.net,PROXY
      - DOMAIN-SUFFIX,jtvnw.net,PROXY
      - DOMAIN-SUFFIX,twitchcdn.net,PROXY
      # Pinterest
      - DOMAIN-SUFFIX,pinterest.com,PROXY
      - DOMAIN-SUFFIX,pinimg.com,PROXY
      # Everything else goes direct
      - MATCH,DIRECT
'''
    write_text(folder / 'mihomo-nodes.yaml', nodes)
    return link


def render(c):
    check_settings(c)
    safe_state()
    enabled = [u for u in c['users'] if u['enabled']]
    xray = {
        'log': {'loglevel': 'warning', 'access': 'none'},
        'stats': {},
        'api': {'tag': 'api', 'listen': f'127.0.0.1:{XRAY_STATS_PORT}', 'services': ['StatsService']},
        'policy': {'levels': {'0': {'statsUserUplink': True, 'statsUserDownlink': True}}},
        'inbounds': [{
            'tag': 'vless-reality', 'listen': '0.0.0.0', 'port': XRAY_PORT_INNER,
            'protocol': 'vless',
            'settings': {'clients': [{'id': u['uuid'], 'email': user_email(u),
                                      'level': 0, 'flow': 'xtls-rprx-vision'} for u in enabled],
                         'decryption': 'none'},
            'streamSettings': {'network': 'tcp', 'security': 'reality',
                               'realitySettings': {'show': False, 'target': c['target'], 'xver': 0,
                                                  'serverNames': [c['sni']], 'privateKey': c['private_key'],
                                                  'shortIds': [c['short_id']]}},
            'sniffing': {'enabled': True, 'destOverride': ['http', 'tls'], 'routeOnly': True}
        }],
        'outbounds': [{'tag': 'direct', 'protocol': 'freedom'},
                      {'tag': 'blocked', 'protocol': 'blackhole'}],
        'routing': {'domainStrategy': 'AsIs', 'rules': [
            {'type': 'field', 'ip': ['geoip:private'], 'outboundTag': 'blocked'}
        ]}
    }
    # Xray policy key is "levels" in many forks? Official Xray uses "levels" too.
    mita = {
        'portBindings': [{'port': MIERU_PORT_INNER, 'protocol': 'TCP'}],
        'users': [{'name': u['name'], 'password': u['mieru_password']} for u in enabled],
        'loggingLevel': 'WARN', 'dns': {'dualStack': 'PREFER_IPv4'}
    }
    write_text(STATE / 'xray.json', json.dumps(xray, indent=2) + '\n', 0o644)
    write_text(STATE / 'mita.json', json.dumps(mita, indent=2) + '\n', 0o644)
    if c.get('naive_domain'):
        # The plugin expects an internal Caddy :443 listener; Docker maps external 8443->443.
        auth_lines = '\n'.join('        basic_auth ' + json.dumps(u['name']) + ' ' +
                               json.dumps(u['naive_password']) for u in enabled)
        cf = (f'{{\n    order forward_proxy before file_server\n' 
              f'    admin off\n}}\n\n'
              f':443, {c["naive_domain"]} {{\n'
              f'    tls {{\n        issuer acme {{\n            disable_tlsalpn_challenge\n'
              f'        }}\n    }}\n'
              f'    forward_proxy {{\n{auth_lines}\n'
              f'        hide_ip\n        hide_via\n        probe_resistance\n'
              f'    }}\n'
              f'    root * /usr/share/caddy\n    file_server\n}}\n')
        write_text(STATE / 'Caddyfile', cf, 0o644)
    elif (STATE / 'Caddyfile').exists():
        (STATE / 'Caddyfile').unlink()
    write_text(PORTS, (f"XRAY_PORT={c['xray_port']}\nMIERU_PORT={c['mieru_port']}\n"
                       + (f"NAIVE_PORT={c['naive_port']}\nCOMPOSE_PROFILES=naive\n" if c.get('naive_domain') else '')))

    for u in c['users']:
        client_files(c, u)
    # Keep v3 shortcut for owner to support old operations (only if present).
    first = next((u for u in c['users'] if u['name'] == 'owner'), c['users'][0])
    write_text(STATE / 'clients' / 'vless.txt', (STATE / 'clients' / first['name'] / 'vless.txt').read_text())
    write_text(STATE / 'clients' / 'mieru-client.json', (STATE / 'clients' / first['name'] / 'mieru-client.json').read_text())
    write_text(STATE / 'clients' / 'mihomo-nodes.yaml', (STATE / 'clients' / first['name'] / 'mihomo-nodes.yaml').read_text())
    print(f"Generated configurations for {len(c['users'])} users ({len(enabled)} enabled).")


def init(args):
    if CONFIG.exists():
        fail('Already initialized. Use set-host or restore; credentials are preserved.')
    private, public = keypair()
    c = {'name': name_ok(args.name), 'host': host_ok(args.host), 'sni': sni_ok(args.sni),
         'target': args.target or sni_ok(args.sni) + ':443',
         'private_key': private, 'public_key': public, 'short_id': secrets.token_hex(8),
         'xray_port': port_ok(args.xray_port), 'mieru_port': port_ok(args.mieru_port),
         'naive_domain': sni_ok(args.naive_domain) if args.naive_domain else None,
         'naive_port': port_ok(args.naive_port),
         'users': [new_user('owner')]}
    save_settings(c); render(c)
    print('Installed user: owner. Run vpn.sh user add NAME for family members.')


def change_host(args):
    c = load_settings(); c['host'] = host_ok(args.host)
    save_settings(c); render(c)
    print('Only endpoint changed; all user credentials preserved.')


def naive_enable(args):
    c = load_settings()
    domain = sni_ok(args.domain)
    if c.get('naive_domain') and c['naive_domain'] != domain:
        fail('Naive is already enabled with a different domain. Move it using a reviewed migration.')
    c['naive_domain'] = domain
    c['naive_port'] = port_ok(args.port)
    save_settings(c)
    render(c)
    print('Naive configured; start Caddy and ensure HTTP-01 port 80 is reachable.')


def user_action(args):
    c = load_settings()
    name = name_ok(args.name)
    user = next((u for u in c['users'] if u['name'] == name), None)
    if args.action == 'add':
        if user:
            fail(f'User already exists: {name}')
        c['users'].append(new_user(name))
    elif args.action == 'disable':
        if user is None:
            fail(f'Unknown user: {name}')
        user['enabled'] = False
    elif args.action == 'enable':
        if user is None:
            fail(f'Unknown user: {name}')
        user['enabled'] = True
    else:
        fail(f'Unsupported action: {args.action}')
    if not any(u['enabled'] for u in c['users']):
        fail('Cannot disable the final active user; keep at least one active account.')
    save_settings(c); render(c)
    print(f"User {name}: {args.action}. Apply new configs to containers before sharing credentials.")


def list_users(_):
    c = load_settings()
    print('USER\tENABLED\tVLESS PROFILE')
    for u in c['users']:
        print(f"{u['name']}\t{str(u['enabled']).lower()}\tstate/clients/{u['name']}/vless.txt")


def show_user(args):
    c = load_settings(); user = next((u for u in c['users'] if u['name'] == name_ok(args.name)), None)
    if not user:
        fail('User not found')
    print('DISABLED - profile is not authorized by either proxy' if not user['enabled'] else 'ENABLED')
    print((STATE / 'clients' / user['name'] / 'vless.txt').read_text().strip())
    print(f"Mieru config: {STATE / 'clients' / user['name'] / 'mieru-client.json'}")
    if c.get('naive_domain'):
        print(f"Naive config: {STATE / 'clients' / user['name'] / 'naive-client.json'}")
        print('Naive requires a separate compatible client with a valid TLS certificate.')
    print(f"mihomo nodes: {STATE / 'clients' / user['name'] / 'mihomo-nodes.yaml'}")


def backup(args):
    c = load_settings()
    output = Path(args.output).expanduser().resolve()
    if output.exists():
        fail('Backup destination exists')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(output.parent)) as temporary:
        tmp = Path(temporary)
        with tarfile.open(tmp / 'settings.tgz', 'w:gz') as tar:
            tar.add(CONFIG, arcname='settings.json', recursive=False)
            db = STATE / 'usage.sqlite3'
            if db.exists():
                from usage import snapshot_database
                snapshot_database(db, tmp / 'usage.sqlite3')
                tar.add(tmp / 'usage.sqlite3', arcname='usage.sqlite3', recursive=False)
        os.chmod(tmp / 'settings.tgz', 0o600)
        os.replace(tmp / 'settings.tgz', output)
    print(f'Wrote plaintext secret backup to {output}. Encrypt immediately with age -p!')


def restore(args):
    if CONFIG.exists():
        fail('Already initialized. Cannot overwrite.')
    src = Path(args.file).expanduser().resolve()
    with tarfile.open(src, 'r:gz') as tar:
        files = tar.getmembers()
        names = {x.name for x in files}
        if (names not in ({'settings.json'}, {'settings.json', 'usage.sqlite3'}) or
                any(not x.isfile() for x in files) or
                any(x.size > (128 * 1024 * 1024 if x.name == 'usage.sqlite3' else 1024 * 1024) for x in files)):
            fail('Invalid backup content')
        c = upgraded(json.loads(tar.extractfile('settings.json').read().decode('utf-8')))
        check_settings(c)
        if args.host:
            c['host'] = host_ok(args.host)
        db_blob = tar.extractfile('usage.sqlite3').read() if 'usage.sqlite3' in names else None
    if db_blob:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_tmp = Path(tmpdir) / 'usage.sqlite3'
            db_tmp.write_bytes(db_blob)
            try:
                with sqlite3.connect(f'file:{db_tmp}?mode=ro', uri=True) as con:
                    if con.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                        fail('Bad usage database in backup')
            except sqlite3.DatabaseError:
                fail('Invalid usage database in backup')
    save_settings(c)
    if db_blob:
        write_bytes_atomic(STATE / 'usage.sqlite3', db_blob)
    render(c)
    print('Restored original per-user credentials and available usage history.')


def write_bytes_atomic(dest, payload):
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.pending-', dir=str(dest.parent))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(payload)
        os.chmod(tmp, 0o600)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    init_p = sub.add_parser('init')
    init_p.add_argument('--host', required=True)
    init_p.add_argument('--name', default='portable')
    init_p.add_argument('--sni', required=True)
    init_p.add_argument('--target')
    init_p.add_argument('--xray-port', type=int, default=443)
    init_p.add_argument('--mieru-port', type=int, default=10443)
    init_p.add_argument('--naive-domain', help='DNS name with A record pointing to the VPS')
    init_p.add_argument('--naive-port', type=int, default=8443)
    init_p.set_defaults(handler=init)
    naive_p = sub.add_parser('naive-enable')
    naive_p.add_argument('--domain', required=True)
    naive_p.add_argument('--port', type=int, default=8443)
    naive_p.set_defaults(handler=naive_enable)
    host_p = sub.add_parser('set-host')
    host_p.add_argument('--host', required=True)
    host_p.set_defaults(handler=change_host)
    sub.add_parser('render').set_defaults(handler=lambda _: (save_settings(load_settings()), render(load_settings())))
    sub.add_parser('users').set_defaults(handler=list_users)
    user_p = sub.add_parser('user')
    user_p.add_argument('action', choices=['add', 'disable', 'enable'])
    user_p.add_argument('name')
    user_p.set_defaults(handler=user_action)
    show_p = sub.add_parser('show')
    show_p.add_argument('name'); show_p.set_defaults(handler=show_user)
    backup_p = sub.add_parser('backup')
    backup_p.add_argument('--output', required=True); backup_p.set_defaults(handler=backup)
    restore_p = sub.add_parser('restore')
    restore_p.add_argument('--file', required=True)
    restore_p.add_argument('--host')
    restore_p.set_defaults(handler=restore)
    a = p.parse_args()
    a.handler(a)


if __name__ == '__main__':
    try:
        main()
    except (json.JSONDecodeError, ValueError, OSError, KeyError, TypeError, sqlite3.DatabaseError, tarfile.TarError) as exc:
        fail(str(exc))
