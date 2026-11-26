#!/usr/bin/env python3
"""Persist Xray per-user counters and show Mieru's built-in 1/30-day windows.

Run `collect` every minute via systemd timer. Runtime source: local Xray Stats API
inside the container; the API is NEVER published to the internet.
"""
import argparse
import datetime as dt
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / 'state' / 'usage.sqlite3'
SETTINGS = ROOT / 'state' / 'settings.json'
STAT = re.compile(r'^user>>>([a-zA-Z0-9_-]{1,32})@portable\.invalid>>>traffic>>>(uplink|downlink)$')


def database(con):
    con.execute('''CREATE TABLE IF NOT EXISTS last_counter (
                   username TEXT NOT NULL, direction TEXT NOT NULL,
                   epoch TEXT NOT NULL, value INTEGER NOT NULL CHECK(value >= 0),
                   PRIMARY KEY(username, direction))''')
    con.execute('''CREATE TABLE IF NOT EXISTS total_usage (
                   username TEXT NOT NULL, direction TEXT NOT NULL,
                   bytes INTEGER NOT NULL DEFAULT 0 CHECK(bytes >= 0),
                   PRIMARY KEY(username, direction))''')
    con.execute('''CREATE TABLE IF NOT EXISTS day_usage (
                   date TEXT NOT NULL, username TEXT NOT NULL, direction TEXT NOT NULL,
                   bytes INTEGER NOT NULL DEFAULT 0 CHECK(bytes >= 0),
                   PRIMARY KEY(date, username, direction))''')


def snapshot_database(source, dest):
    with sqlite3.connect(source) as input_db, sqlite3.connect(dest) as output_db:
        input_db.backup(output_db)


def parse_stats(payload):
    """Parse output of `xray api statsquery`; reject an unexpected response."""
    data = json.loads(payload)
    if not isinstance(data, dict) or not isinstance(data.get('stat', []), list):
        raise ValueError('Unexpected Xray stats API structure')
    counters = {}
    for entry in data.get('stat', []):
        match = STAT.fullmatch(entry.get('name', ''))
        if not match:
            continue
        n = int(entry['value'])
        if n < 0:
            raise ValueError('Negative Xray counter')
        key = (match.group(1), match.group(2))
        counters[key] = n
    return counters


def apply_snapshot(con, counters, epoch, date):
    """Idempotent delta accumulation. A changed process epoch starts new counters.

    Last minute of traffic may be lost if Xray crashes between polls; there is
    no exact at-most-once guarantee across an external service and SQLite.
    """
    with con:
        database(con)
        for (user, direction), value in counters.items():
            previous = con.execute('SELECT epoch, value FROM last_counter WHERE username=? AND direction=?',
                                   (user, direction)).fetchone()
            delta = value if not previous or previous[0] != epoch or previous[1] > value else value - previous[1]
            con.execute('''INSERT INTO last_counter(username,direction,epoch,value) VALUES(?,?,?,?)
                           ON CONFLICT(username,direction) DO UPDATE SET epoch=excluded.epoch,value=excluded.value''',
                        (user, direction, epoch, value))
            if delta:
                con.execute('''INSERT INTO total_usage(username,direction,bytes) VALUES(?,?,?)
                               ON CONFLICT(username,direction) DO UPDATE SET bytes=bytes+excluded.bytes''',
                            (user, direction, delta))
                con.execute('''INSERT INTO day_usage(date,username,direction,bytes) VALUES(?,?,?,?)
                               ON CONFLICT(date,username,direction) DO UPDATE SET bytes=bytes+excluded.bytes''',
                            (date, user, direction, delta))
    return sum(max(0, val) for val in counters.values())


def docker_command(*args):
    p = subprocess.run(['docker', *args], cwd=ROOT, capture_output=True, text=True, timeout=20)
    if p.returncode:
        raise RuntimeError(f"Docker operation failed: {' '.join(args[:3])}: {p.stderr.strip()[:250]}")
    return p.stdout


def collect():
    DB.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Prevent concurrent timer/manual samples from arriving out of order.
    lock = DB.parent / '.usage.lock'
    with open(lock, 'a+b') as lockfile:
        os.chmod(lock, 0o600)
        fcntl.flock(lockfile.fileno(), fcntl.LOCK_EX)
        cid = docker_command('compose', 'ps', '-q', 'xray').strip()
        if not cid:
            raise RuntimeError('Xray container is not running')
        epoch = docker_command('inspect', '-f', '{{.State.StartedAt}}', cid).strip()
        if not epoch or epoch.startswith('0001-'):
            raise RuntimeError('Cannot determine Xray process epoch')
        raw = docker_command('compose', 'exec', '-T', 'xray', 'xray', 'api', 'statsquery',
                             '--server=127.0.0.1:10085', '-pattern', 'user>>>')
        counters = parse_stats(raw)
        with sqlite3.connect(DB, timeout=20) as con:
            apply_snapshot(con, counters, epoch, dt.datetime.now(dt.timezone.utc).date().isoformat())
        os.chmod(DB, 0o600)
    print(f'Collected {len(counters)} per-user counters from Xray (no reset).')


def size(n):
    n = float(n)
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if n < 1024 or unit == 'TiB':
            return f'{n:.1f} {unit}'
        n /= 1024


def raw_usage(date=None, month=None):
    if not DB.exists():
        return {}
    with sqlite3.connect(f'file:{DB}?mode=ro', uri=True) as con:
        if date:
            table, where, args = 'day_usage', ' WHERE date=?', (date,)
        elif month:
            table, where, args = 'day_usage', ' WHERE date LIKE ?', (month + '-%',)
        else:
            table, where, args = 'total_usage', '', ()
        data = {}
        for user, direction, value in con.execute(f'SELECT username,direction,bytes FROM {table}{where}', args):
            data.setdefault(user, {})[direction] = value
    return data


def report(date=None, month=None):
    if not SETTINGS.exists():
        raise RuntimeError('Run install.sh first')
    config = json.loads(SETTINGS.read_text(encoding='utf-8'))
    users = config.get('users') or [{'name': config.get('mieru_username', 'owner'), 'enabled': True}]
    usage = raw_usage(date=date, month=month)
    print(f'XRAY VLESS | {date or month or "CUMULATIVE (since first enabled collection)"} | bytes counted at application layer')
    print(f'{"User":<18} {"Enabled":<9} {"Upload":>13} {"Download":>13} {"Total":>13}')
    for u in users:
        k = u['name']
        row = usage.get(k, {})
        up, down = row.get('uplink', 0), row.get('downlink', 0)
        print(f"{k:<18} {str(u['enabled']):<9} {size(up):>13} {size(down):>13} {size(up+down):>13}")
    if date is None and month is None:
        print('\nMieru uses separate rolling-window counters; they are NOT included above.')
        try:
            print(docker_command('compose', 'exec', '-T', 'mieru', 'mita', 'get', 'users').strip())
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            print(f'Mieru metrics unavailable: {exc}')
        print('Mieru: 1-day / 30-day rolling windows, not lifetime totals. Retained in its Docker volume only.')
    print('Note: Xray traffic between the final sample and an abrupt container failure can be lost.')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('collect')
    sub.add_parser('report')
    d = sub.add_parser('day')
    d.add_argument('date', help='UTC date, YYYY-MM-DD')
    m = sub.add_parser('month')
    m.add_argument('month', help='UTC month, YYYY-MM')
    args = p.parse_args()
    if args.cmd == 'collect':
        collect()
    elif args.cmd == 'report':
        report()
    elif args.cmd == 'day':
        if dt.date.fromisoformat(args.date).isoformat() != args.date:
            raise ValueError('Use YYYY-MM-DD')
        report(date=args.date)
    elif args.cmd == 'month':
        if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', args.month):
            raise ValueError('Use YYYY-MM')
        report(month=args.month)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError, sqlite3.DatabaseError, subprocess.TimeoutExpired) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        sys.exit(1)
