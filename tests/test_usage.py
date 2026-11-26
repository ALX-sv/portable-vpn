import importlib.util
import pathlib
import sqlite3
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1]/'scripts/usage.py'
spec = importlib.util.spec_from_file_location('usage', SCRIPT)
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)


class UsageTests(unittest.TestCase):
    def test_parse_only_our_emails(self):
        raw = '''{"stat": [
          {"name":"user>>>mother@portable.invalid>>>traffic>>>downlink","value":"2048"},
          {"name":"user>>>mother@portable.invalid>>>traffic>>>uplink","value":1000},
          {"name":"inbound>>>foo>>>traffic>>>uplink","value":99999},
          {"name":"user>>>root@example.com>>>traffic>>>uplink","value":456}]}'''
        parsed = usage.parse_stats(raw)
        self.assertEqual(parsed, {('mother','downlink'):2048,('mother','uplink'):1000})
        with self.assertRaises(ValueError):
            usage.parse_stats('{"stat":"broken"}')

    def test_snapshot_idempotent_increments_restarts_and_days(self):
        with tempfile.TemporaryDirectory() as tmp:
            with sqlite3.connect(pathlib.Path(tmp)/'usage.db') as con:
                usage.apply_snapshot(con, {('mother','uplink'):100,('mother','downlink'):500}, 'e1', '2026-11-07')
                usage.apply_snapshot(con, {('mother','uplink'):100,('mother','downlink'):500}, 'e1', '2026-11-07')
                usage.apply_snapshot(con, {('mother','uplink'):150,('mother','downlink'):750}, 'e1', '2026-11-07')
                usage.apply_snapshot(con, {('mother','uplink'):30,('mother','downlink'):40}, 'e2', '2026-11-08')
                rows = dict(con.execute("SELECT direction,bytes FROM total_usage WHERE username='mother'"))
                self.assertEqual(rows, {'uplink':180,'downlink':790})
                self.assertEqual(con.execute('SELECT SUM(bytes) FROM day_usage').fetchone()[0], 970)
                self.assertEqual(con.execute("SELECT SUM(bytes) FROM day_usage WHERE date='2026-11-08'").fetchone()[0],70)


if __name__ == '__main__':
    unittest.main()
