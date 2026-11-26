"""Pure validations in preflight, without external network calls."""
import importlib.util
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'scripts' / 'preflight.py'
spec = importlib.util.spec_from_file_location('vpnpreflight', SOURCE)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class PreflightTests(unittest.TestCase):
    def test_port_limits(self):
        self.assertEqual(module.check_port(443), 443)
        self.assertEqual(module.check_port(10443), 10443)
        for port in (0, 22, 79, 65536):
            with self.subTest(port=port), self.assertRaises(ValueError):
                module.check_port(port)

    def test_localhost_ipv4_lookup(self):
        self.assertIn('127.0.0.1', module.ipv4_lookup('127.0.0.1'))
