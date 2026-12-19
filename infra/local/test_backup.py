import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock

spec = importlib.util.spec_from_file_location('local_backup', Path(__file__).with_name('backup.py'))
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


class BackupRecovery(unittest.TestCase):
    def test_restore_start_bootstraps_a_legacy_single_broker_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / 'config'
            config.mkdir()
            files = {
                'Caddyfile': 'fixture caddy',
                'ca.crt': 'fixture ca certificate',
                'ca.key': 'fixture ca key',
                'chat-redis.key': 'fixture redis key',
            }
            required = set()
            for relative in ('compose.yaml', 'infra/broker/compose.yaml', 'infra/local/compose.restore-p3.yaml', 'infra/audit/compose.yaml'):
                required.update(re.findall(r'\$\{([A-Z_][A-Z_0-9]*):\?', (backup.ROOT / relative).read_text()))
            required = {name for name in required if not name.startswith('BROKER_')}
            values = {name: 'fixture-only-0123456789012345678901234567890123456789' for name in required}
            values.update(LOCAL_HTTPS_BIND='0.0.0.0', LOCAL_PUBLIC_HOST='vault.local',
                          LOCAL_LAN_IP='192.168.0.7', WEB_ORIGIN='https://vault.local:3445')
            files['environment.env'] = ''.join(f'{name}={value}\n' for name, value in sorted(values.items()))
            config_entries = []
            for name, content in files.items():
                path = config / name
                path.write_text(content)
                config_entries.append({'file': name, 'sha256': backup.digest(path)})
            prefix = 'streaming-restore-fixture'
            archive = root / 'volume-00.tar'
            archive.write_bytes(b'fixture volume archive')
            manifest = {
                'version': 1,
                'project': 'streaming-local',
                'volumes': [{'name': 'streaming-local_broker-data', 'logicalName': 'broker-data',
                             'file': archive.name, 'sha256': backup.digest(archive)}],
                'config': config_entries,
                'images': {'proxy': 'sha256:fixture', 'audit': 'sha256:audit-fixture',
                           'broker': 'rabbitmq:4.1-management'},
            }
            (root / 'manifest.json').write_text(json.dumps(manifest))
            sockets = [Mock() for _ in range(4)]
            for index, sock in enumerate(sockets):
                sock.getsockname.return_value = ('127.0.0.1', 45000 + index)
            real_subprocess_run = subprocess.run

            def docker_call(*args, timeout=180):
                if args[:2] == ('network', 'ls'):
                    return 'network-id'
                if args[:2] == ('network', 'inspect'):
                    return '[]'
                if args[0] == 'compose' and args[-2:] == ('config', '--quiet'):
                    result = real_subprocess_run(['docker', *args], capture_output=True, text=True, timeout=timeout)
                    if result.returncode:
                        raise AssertionError('legacy recovery Compose config failed: ' + result.stderr)
                    return result.stdout
                if 'rabbitmq-diagnostics' in args:
                    return 'Running Nodes\n rabbit@broker\n rabbit@broker-2\n rabbit@broker-3\n'
                if 'list_queues' in args:
                    return json.dumps([{'name': 'fixture', 'type': 'quorum', 'leader': 'rabbit@broker',
                                        'members': ['rabbit@broker', 'rabbit@broker-2', 'rabbit@broker-3']}])
                return ''

            def fake_openssl(args, **kwargs):
                if args[0] == 'docker':
                    return Mock(returncode=1, stdout='')
                state = Path(kwargs['cwd'])
                for flag in ('-keyout', '-out'):
                    if flag in args:
                        (state / args[args.index(flag) + 1]).write_text('fixture generated material')
                return Mock(returncode=0, stdout='')

            with patch.object(backup, 'docker', side_effect=docker_call) as docker, \
                    patch.object(backup.subprocess, 'run', side_effect=fake_openssl), \
                    patch.object(backup, 'ensure_catalog_cache') as prepare_cache, \
                    patch.object(backup.socket, 'socket', side_effect=sockets), patch('builtins.print'):
                backup.restore(root, prefix, start=True)
            self.assertEqual(prepare_cache.call_args.args[0].resolve(), (root / (prefix + '-state')).resolve())
            runtime = json.loads((root / (prefix + '.runtime.json')).read_text())
            self.assertEqual(runtime['services']['core']['environment']['CATALOG_CACHE_ENABLED'], 'false')
            env = dict(line.split('=', 1) for line in (root / (prefix + '-state/environment.env')).read_text().splitlines())
            self.assertEqual(env['LOCAL_HTTPS_BIND'], '127.0.0.1')
            self.assertEqual(env['LOCAL_PUBLIC_HOST'], 'localhost')
            self.assertEqual(env['LOCAL_LAN_IP'], '127.0.0.1')
            self.assertTrue(env['WEB_ORIGIN'].startswith('https://localhost:'))
            self.assertEqual(docker.call_args.args[:2], ('compose', '--env-file'))
            self.assertIn(str(backup.ROOT / 'infra/audit/compose.yaml'), docker.call_args.args)
            # Legacy single-node backups have no cluster cookie and still call their image `broker`.
            self.assertGreaterEqual(len(env['BROKER_ERLANG_COOKIE']), 32)
            self.assertTrue((root / (prefix + '-state/broker-definitions.json')).is_file())
            runtime = json.loads((root / (prefix + '.runtime.json')).read_text())
            self.assertNotIn('broker', runtime['services'])
            for node in ('broker-1', 'broker-2', 'broker-3'):
                self.assertEqual(runtime['services'][node]['image'], 'rabbitmq:4.1-management')
            node_start = next(i for i, call in enumerate(docker.call_args_list)
                              if call.args and call.args[0] == 'compose' and call.args[-3:] == ('broker-1', 'broker-2', 'broker-3'))
            compose_preflight = next(i for i, call in enumerate(docker.call_args_list)
                                     if call.args and call.args[0] == 'compose' and call.args[-2:] == ('config', '--quiet'))
            import_definitions = next(i for i, call in enumerate(docker.call_args_list)
                                      if 'rabbitmqctl' in call.args and 'import_definitions' in call.args)
            self.assertLess(compose_preflight, node_start)
            self.assertLess(node_start, import_definitions)
            final_start = next(i for i, call in enumerate(docker.call_args_list)
                               if call.args and call.args[0] == 'compose' and 'gateway-2=0' in call.args)
            self.assertLess(import_definitions, final_start,
                            'broker nodes and definitions are ready before dependent services')
            # A backup made before ADR-029 gets its own Chat Redis credential; the ACL holds only the hash.
            password = env['CHAT_REDIS_PASSWORD']
            acl = (root / (prefix + '-state/chat-redis.acl')).read_text()
            self.assertGreaterEqual(len(password), 32)
            self.assertNotIn(password, acl)
            self.assertIn('#' + hashlib.sha256(password.encode()).hexdigest(), acl)
            self.assertIn('user default off', acl)
            # A backup made before ADR-031 gets the current Caddyfile, which trusts only the restored WAF address.
            # The edge zone (WAF and Caddy) gets its own free subnet, separate from the API zone.
            self.assertEqual((env['LOCAL_SUBNET'], env['LOCAL_EDGE_SUBNET']), ('192.168.240.0/24', '192.168.241.0/24'))
            self.assertEqual((env['LOCAL_WAF_IP'], env['LOCAL_EDGE_PROXY_IP']), ('192.168.241.2', '192.168.241.3'))
            caddyfile = (root / (prefix + '-state/Caddyfile')).read_text()
            self.assertIn('trusted_proxies static {$LOCAL_WAF_IP}', caddyfile)
            self.assertIn('header_up X-Forwarded-For {client_ip}', caddyfile)
            # A backup made before ADR-040 has no mobile entry: the restored copy gets its own reverse proxy,
            # port, origin and addresses, all inside the same two zones as the browser entry.
            self.assertEqual((env['LOCAL_EDGE_MOBILE_PROXY_IP'], env['LOCAL_INGRESS_MOBILE_PROXY_IP']),
                             ('192.168.241.4', '192.168.242.3'))
            self.assertEqual(env['P1_MOBILE_HTTPS_PORT'], '45003')
            self.assertEqual(env['MOBILE_ORIGIN'], 'https://localhost:45003')
            self.assertNotEqual(env['P1_MOBILE_HTTPS_PORT'], env['P1_HTTPS_PORT'])
            mobile = (root / (prefix + '-state/Caddyfile.mobile')).read_text()
            self.assertIn('trusted_proxies static {$LOCAL_WAF_IP}', mobile)
            self.assertIn('{$MOBILE_ORIGIN', mobile)
            self.assertNotIn('web:3443', mobile)
            # Mounted files keep the installation modes; secrets that are never mounted stay private.
            if os.name == 'posix':
                mode = lambda name: (root / (prefix + '-state') / name).stat().st_mode & 0o777
                self.assertEqual({name: mode(name) for name in ('ca.crt', 'chat-redis.key', 'chat-redis.acl', 'ca.key', 'environment.env')},
                                 {'ca.crt': 0o644, 'chat-redis.key': 0o644, 'chat-redis.acl': 0o644, 'ca.key': 0o600, 'environment.env': 0o600})

    def test_restore_keeps_an_existing_chat_redis_password(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            env = {'CHAT_REDIS_PASSWORD': 'p' * 48}
            backup.ensure_chat_redis_credential(state, env)
            self.assertEqual(env['CHAT_REDIS_PASSWORD'], 'p' * 48)
            acl = (state / 'chat-redis.acl').read_text()
            self.assertIn('#' + hashlib.sha256(b'p' * 48).hexdigest(), acl)
            for denied in ('-@dangerous', '-script|flush', '-function', 'resetchannels', '~chat:*'):
                self.assertIn(denied, acl)

    def test_restore_keeps_a_caddyfile_that_already_trusts_the_waf(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'Caddyfile').write_text('servers {\n  trusted_proxies static {$LOCAL_WAF_IP}\n}\n')
            backup.ensure_waf_trust(state)
            self.assertEqual((state / 'Caddyfile').read_text(), 'servers {\n  trusted_proxies static {$LOCAL_WAF_IP}\n}\n')

    def source(self, root):
        path = root / 'volume-00.tar'
        path.write_bytes(b'fixture archive')
        entry = {'name': 'streaming-local_fixture', 'file': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        (root / 'manifest.json').write_text(json.dumps({'version': 1, 'project': 'streaming-local', 'volumes': [entry], 'config': []}))
        return path

    def test_corrupt_archive_is_rejected_before_any_docker_operation(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(backup, 'docker') as docker:
            root = Path(directory)
            path = self.source(root)
            path.write_bytes(b'corrupt')
            with self.assertRaisesRegex(RuntimeError, 'checksum'):
                backup.restore(root, 'streaming-restore-fixture')
            docker.assert_not_called()

    def test_existing_recovery_volume_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(backup, 'docker') as docker, patch.object(backup.subprocess, 'run', return_value=Mock(returncode=0)):
            root = Path(directory)
            self.source(root)
            with self.assertRaisesRegex(RuntimeError, 'overwrite'):
                backup.restore(root, 'streaming-restore-fixture')
            docker.assert_not_called()

    def test_partial_stop_failure_still_restarts_only_original_running_containers(self):
        containers = [{'Id': 'owned-running', 'State': {'Running': True}}, {'Id': 'owned-stopped', 'State': {'Running': False}}]
        for item in containers:
            item.update(Config={'Labels': {'com.docker.compose.service': item['Id']}}, Image='sha256:fixture')
        with tempfile.TemporaryDirectory() as directory, patch.object(backup, 'inventory', return_value=(containers, [])), patch.object(backup, 'docker', side_effect=[RuntimeError('stop failed'), '']) as docker:
            with self.assertRaisesRegex(RuntimeError, 'stop failed'):
                backup.backup(Path(directory) / 'new')
            self.assertEqual(('start', 'owned-running'), docker.call_args_list[-1].args)
            self.assertFalse((Path(directory) / 'new/manifest.json').exists())


if __name__ == '__main__':
    unittest.main()
