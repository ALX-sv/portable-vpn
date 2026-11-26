"""Run: python3 -m unittest discover -s tests -v"""
import json
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

SOURCE = pathlib.Path(__file__).resolve().parents[1]


class PortableVPNTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name) / 'vpn'
        shutil.copytree(SOURCE, self.root, ignore=shutil.ignore_patterns('state', '__pycache__', '.git', 'backups'))
        self.script = self.root / 'scripts' / 'vpnctl.py'

    def tearDown(self):
        self.temp.cleanup()

    def cli(self, *args, success=True):
        p = subprocess.run([sys.executable, self.script, *args], text=True, capture_output=True)
        if success:
            self.assertEqual(p.returncode, 0, p.stderr)
        else:
            self.assertNotEqual(p.returncode, 0)
        return p

    def init(self):
        self.cli('init', '--host', '203.0.113.10', '--sni', 'www.microsoft.com')
        return json.loads((self.root / 'state/settings.json').read_text())

    def test_init_has_owner_and_stats_api_not_exposed(self):
        c = self.init()
        xray = json.loads((self.root / 'state/xray.json').read_text())
        mita = json.loads((self.root / 'state/mita.json').read_text())
        self.assertEqual(c['users'][0]['name'], 'owner')
        self.assertEqual(xray['inbounds'][0]['settings']['clients'][0]['id'], c['users'][0]['uuid'])
        self.assertEqual(xray['policy']['levels']['0']['statsUserUplink'], True)
        self.assertEqual(xray['policy']['levels']['0']['statsUserDownlink'], True)
        self.assertEqual(xray['api']['listen'], '127.0.0.1:10085')
        self.assertEqual(len(xray['inbounds']), 1) # No public admin inbound
        self.assertEqual(mita['users'][0]['password'], c['users'][0]['mieru_password'])
        self.assertIn('203.0.113.10', (self.root / 'state/clients/owner/vless.txt').read_text())
        self.assertEqual((self.root / '.env').read_text(), 'XRAY_PORT=443\nMIERU_PORT=10443\n')

    def test_add_disable_enable_user_and_profiles(self):
        c = self.init()
        self.cli('user', 'add', 'mother')
        self.cli('user', 'add', 'friend-1')
        c = json.loads((self.root / 'state/settings.json').read_text())
        self.assertEqual(len(c['users']), 3)
        self.assertEqual(len({u['uuid'] for u in c['users']}), 3)
        self.assertEqual(len({u['mieru_password'] for u in c['users']}), 3)
        self.assertTrue((self.root/'state/clients/friend-1/mihomo-nodes.yaml').exists())
        xray = json.loads((self.root/'state/xray.json').read_text())
        self.assertEqual(len(xray['inbounds'][0]['settings']['clients']), 3)
        self.assertEqual({u['email'] for u in xray['inbounds'][0]['settings']['clients']},
                         {'owner@portable.invalid','mother@portable.invalid','friend-1@portable.invalid'})
        credentials = c['users'][1].copy()
        self.cli('user', 'disable', 'mother')
        xray = json.loads((self.root/'state/xray.json').read_text())
        mita = json.loads((self.root/'state/mita.json').read_text())
        self.assertNotIn('mother@portable.invalid', [x['email'] for x in xray['inbounds'][0]['settings']['clients']])
        self.assertNotIn('mother', [x['name'] for x in mita['users']])
        self.cli('user', 'enable', 'mother')
        c = json.loads((self.root/'state/settings.json').read_text())
        self.assertEqual(c['users'][1], credentials)
        self.cli('user','add','mother', success=False)
        self.cli('user','add','../escape', success=False)
        self.cli('show', 'nonexistent', success=False)

    def test_set_host_reuses_all_user_secrets(self):
        self.init()
        self.cli('user','add','friend')
        original = json.loads((self.root/'state/settings.json').read_text())
        self.cli('set-host','--host','new.example.net')
        new = json.loads((self.root/'state/settings.json').read_text())
        self.assertEqual({k: v for k,v in original.items() if k != 'host'},
                         {k: v for k,v in new.items() if k != 'host'})
        self.assertIn('new.example.net', (self.root/'state/clients/friend/vless.txt').read_text())
        self.cli('init','--host','198.51.100.100','--sni','example.com', success=False)

    def test_backup_restores_users_and_usage(self):
        self.init()
        self.cli('user','add','dad')
        import sqlite3
        db = self.root/'state/usage.sqlite3'
        with sqlite3.connect(db) as con:
            con.execute('CREATE TABLE total_usage(username TEXT,direction TEXT,bytes INTEGER)')
            con.execute('INSERT INTO total_usage VALUES(?,?,?)', ('dad','uplink',100000))
        original = json.loads((self.root/'state/settings.json').read_text())
        archive = pathlib.Path(self.temp.name)/'backup.tgz'
        self.cli('backup','--output',str(archive))
        with tarfile.open(archive) as t:
            self.assertEqual(set(t.getnames()), {'settings.json','usage.sqlite3'})
        shutil.rmtree(self.root/'state')
        (self.root/'.env').unlink()
        self.cli('restore','--file',str(archive),'--host','198.51.100.8')
        new = json.loads((self.root/'state/settings.json').read_text())
        self.assertEqual(new['users'], original['users'])
        self.assertEqual(new['private_key'], original['private_key'])
        self.assertEqual(new['host'], '198.51.100.8')
        with sqlite3.connect(self.root/'state/usage.sqlite3') as con:
            self.assertEqual(con.execute('SELECT bytes FROM total_usage').fetchone()[0],100000)

    def test_naive_independent_users_and_disable(self):
        self.cli('init','--host','203.0.113.10','--sni','www.microsoft.com',
                 '--naive-domain','vpn.example.net','--naive-port','8443')
        self.cli('user','add','mother')
        self.cli('user','add','friend')
        c=json.loads((self.root/'state/settings.json').read_text())
        self.assertEqual(len({u['naive_password'] for u in c['users']}),3)
        cf=(self.root/'state/Caddyfile').read_text()
        self.assertIn(':443, vpn.example.net',cf)
        self.assertIn('disable_tlsalpn_challenge',cf)
        for u in c['users']:
            self.assertIn('basic_auth "'+u['name']+'" "'+u['naive_password']+'"',cf)
        self.assertIn('COMPOSE_PROFILES=naive',(self.root/'.env').read_text())
        self.assertIn('vpn.example.net:8443',(self.root/'state/clients/mother/naive-client.json').read_text())
        self.cli('user','disable','mother')
        cf=(self.root/'state/Caddyfile').read_text()
        self.assertNotIn('basic_auth "mother"',cf)
        self.assertIn('basic_auth "friend"',cf)
        self.cli('user','enable','mother')
        new=json.loads((self.root/'state/settings.json').read_text())
        self.assertEqual(new['users'],c['users'])

    def test_naive_backup_and_host_migration(self):
        self.cli('init','--host','203.0.113.10','--sni','www.microsoft.com',
                 '--naive-domain','vpn.example.net')
        before=json.loads((self.root/'state/settings.json').read_text())
        archive=pathlib.Path(self.temp.name)/'backup.tgz'
        self.cli('backup','--output',str(archive))
        shutil.rmtree(self.root/'state'); (self.root/'.env').unlink()
        self.cli('restore','--file',str(archive),'--host','198.51.100.123')
        after=json.loads((self.root/'state/settings.json').read_text())
        self.assertEqual(after['users'],before['users'])
        self.assertEqual(after['naive_domain'],'vpn.example.net')
        self.assertIn('COMPOSE_PROFILES=naive',(self.root/'.env').read_text())
        self.assertEqual(after['host'],'198.51.100.123')

    def test_complete_mihomo_profile_with_naive_and_rules(self):
        self.cli('init', '--host', '203.0.113.10', '--sni', 'www.microsoft.com',
                 '--naive-domain', 'vpn.example.org')
        profile = (self.root / 'state/clients/owner/mihomo-nodes.yaml').read_text()
        self.assertEqual(profile.count('\nproxies:'), 1)
        self.assertEqual(profile.count('\nproxy-groups:'), 1)
        self.assertEqual(profile.count('\nrules:'), 1)
        self.assertIn('support-x25519mlkem768: true', profile)
        self.assertIn('name: "portable-owner-Naive"', profile)
        self.assertIn('port: 1081', profile)
        self.assertIn('DOMAIN-SUFFIX,youtube.com,PROXY', profile)
        self.assertIn('DOMAIN-SUFFIX,chatgpt.com,PROXY', profile)
        self.assertTrue(profile.rstrip().endswith('- MATCH,DIRECT'))

    def test_enable_naive_later(self):
        self.init()
        self.assertFalse((self.root/'state/Caddyfile').exists())
        self.cli('naive-enable','--domain','vpn.example.org')
        self.assertTrue((self.root/'state/Caddyfile').exists())
        self.assertTrue((self.root/'state/clients/owner/naive-client.json').exists())

    def test_restores_legacy_v3_credentials(self):
        c = self.init()
        owner = c['users'][0]
        c['uuid'] = owner['uuid']; c['mieru_username']='owner'; c['mieru_password'] = owner['mieru_password']
        del c['users']
        (self.root/'state/settings.json').write_text(json.dumps(c))
        self.cli('user','add','brother')
        new = json.loads((self.root/'state/settings.json').read_text())
        self.assertEqual(new['users'][0]['uuid'], owner['uuid'])
        self.assertEqual(new['users'][0]['mieru_password'], owner['mieru_password'])
        self.assertTrue(new['users'][0]['naive_password'])
        self.assertEqual(new['users'][1]['name'], 'brother')

    def test_reject_duplicate_ports_and_invalid_name(self):
        self.cli('init','--host','203.0.113.10','--sni','www.microsoft.com',
                 '--xray-port','10443','--mieru-port','10443',success=False)
        self.cli('init','--host','203.0.113.10','--sni','example.org',
                 '--name','../unsafe', success=False)
        self.init()
        self.cli('user','add','owner', success=False)
        self.cli('user','disable','owner', success=False)


if __name__ == '__main__':
    unittest.main()
