"""Check boundaries on merged Compose, including bypass regression mutations."""
import copy
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('segmentation_policy', Path(__file__).with_name('network_policy.py'))
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


class NetworkPolicy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as state:
            cls.model = policy.configuration(state)

    def test_merged_deployment_preserves_boundaries(self):
        policy.validate(self.model)

    def test_api_zone_preserves_existing_network_configuration(self):
        # A new explicit driver/label changes Compose's network hash and makes an
        # in-place upgrade try to remove the bridge while old endpoints remain.
        network = self.model['networks']['default']
        self.assertEqual(set(network), {'name', 'ipam'})
        self.assertEqual(network['ipam']['config'], [
            {'subnet': '192.168.254.0/24', 'ip_range': '192.168.254.128/25'}])
        for name, address in (('gateway', '192.168.254.3'), ('gateway-2', '192.168.254.4')):
            self.assertEqual(self.model['services'][name]['networks']['default']['ipv4_address'], address)

    def test_ssr_shares_only_the_internal_presentation_bridge_with_gateways(self):
        services = self.model['services']
        self.assertEqual(policy.networks(services['web']), {'presentation'})
        for name in ('gateway', 'gateway-2'):
            self.assertIn('gateway-api', services[name]['networks']['presentation']['aliases'])
            self.assertNotIn('gateway-api', services[name]['networks']['default'].get('aliases', []))
        altered = copy.deepcopy(self.model)
        altered['services']['web']['networks']['default'] = {}
        with self.assertRaises(AssertionError):
            policy.validate(altered)

    def test_cannot_attach_a_datastore_to_application_network(self):
        for store in policy.STORES:
            altered = copy.deepcopy(self.model)
            altered['services'][store]['networks']['default'] = {}
            with self.subTest(store=store), self.assertRaises(AssertionError):
                policy.validate(altered)

    def test_cannot_publish_a_database_or_use_host_network(self):
        for patch in ({'ports': [{'target': 5432, 'published': '5432'}]}, {'network_mode': 'host'}, {'privileged': True}):
            altered = copy.deepcopy(self.model)
            altered['services']['core-db'].update(patch)
            with self.assertRaises(AssertionError):
                policy.validate(altered)

    def test_gateway_and_auditor_cannot_join_shared_broker_plane(self):
        for service in ('gateway', 'gateway-2', 'web', 'audit'):
            altered = copy.deepcopy(self.model)
            altered['services'][service]['networks']['messaging'] = {}
            with self.subTest(service=service), self.assertRaises(AssertionError):
                policy.validate(altered)

    def test_rabbitmq_members_stay_private_behind_the_tls_endpoint(self):
        services = self.model['services']
        self.assertEqual(policy.networks(services['broker-lb']),
                         {'broker-cluster', 'messaging', 'audit-messaging', 'waf-messaging'})
        for name in ('broker-1', 'broker-2', 'broker-3'):
            self.assertEqual(policy.networks(services[name]), {'broker-cluster'})
            self.assertFalse(services[name].get('ports'))
            altered = copy.deepcopy(self.model)
            altered['services'][name]['networks']['messaging'] = {}
            with self.subTest(node=name), self.assertRaises(AssertionError):
                policy.validate(altered)

    def test_public_entry_reaches_only_the_reverse_proxies(self):
        # ADR-031, ADR-040: the WAF publishes both HTTPS entries and shares the edge zone only with the proxies.
        self.assertEqual(policy.networks(self.model['services']['waf']), {'edge'})
        for name in ('proxy', 'proxy-mobile'):
            self.assertEqual(self.model['services'][name].get('ports', []), [])
        self.assertEqual({int(port['target']) for port in self.model['services']['waf']['ports']}, {8443, 8444})
        for network in ('default', 'messaging', 'media'):
            altered = copy.deepcopy(self.model)
            altered['services']['waf']['networks'][network] = {}
            with self.subTest(network=network), self.assertRaises(AssertionError):
                policy.validate(altered)

    def test_each_client_entry_has_its_own_reverse_proxy_to_the_gateways(self):
        # ADR-040: browser and mobile traffic pass the same WAF but never share a reverse proxy.
        services = self.model['services']
        self.assertEqual(policy.networks(services['proxy']), {'edge', 'gateway-ingress'})
        self.assertEqual(policy.networks(services['proxy-mobile']), {'edge', 'gateway-ingress'})
        self.assertNotEqual(services['proxy']['volumes'][0]['source'], services['proxy-mobile']['volumes'][0]['source'])
        self.assertTrue(services['proxy-mobile']['volumes'][0]['source'].endswith('Caddyfile.mobile'))
        # The Gateways accept the client address from exactly these two proxies.
        for name in ('gateway', 'gateway-2'):
            self.assertEqual(services[name]['environment']['GATEWAY_TRUSTED_PROXIES'], '192.168.252.2,192.168.252.3')
        self.assertEqual(services['proxy']['networks']['gateway-ingress']['ipv4_address'], '192.168.252.2')
        self.assertEqual(services['proxy-mobile']['networks']['gateway-ingress']['ipv4_address'], '192.168.252.3')
        self.assertEqual(services['proxy-mobile']['networks']['edge']['ipv4_address'], '192.168.253.4')
        # Only the WAF may state the client address for either proxy.
        for name in ('proxy', 'proxy-mobile'):
            self.assertEqual(services[name]['environment']['LOCAL_WAF_IP'], '192.168.253.2')

    def test_mobile_entry_cannot_reach_ssr_or_publish_a_port(self):
        for network in ('presentation', 'default', 'messaging', 'media'):
            altered = copy.deepcopy(self.model)
            altered['services']['proxy-mobile']['networks'][network] = {}
            with self.subTest(network=network), self.assertRaises(AssertionError):
                policy.validate(altered)
        for name in ('proxy', 'proxy-mobile'):
            altered = copy.deepcopy(self.model)
            altered['services'][name]['ports'] = [{'target': 3443, 'published': '3443'}]
            with self.subTest(service=name), self.assertRaises(AssertionError):
                policy.validate(altered)
        altered = copy.deepcopy(self.model)
        del altered['services']['proxy-mobile']
        with self.assertRaises((AssertionError, KeyError)):
            policy.validate(altered)

    def test_waf_evidence_crosses_only_through_the_spool(self):
        # ADR-032: the relay shares the spool volume with the WAF and an exclusive bridge with the broker.
        services = self.model['services']
        self.assertEqual(policy.networks(services['waf-relay']), {'waf-messaging'})
        self.assertFalse(policy.networks(services['waf']) & policy.networks(services['waf-relay']))
        self.assertFalse(services['waf-relay'].get('ports'))
        self.assertTrue(services['waf-relay'].get('read_only'))
        for network in ('edge', 'messaging', 'audit-messaging', 'audit-query', 'default'):
            altered = copy.deepcopy(self.model)
            altered['services']['waf-relay']['networks'][network] = {}
            with self.subTest(network=network), self.assertRaises(AssertionError):
                policy.validate(altered)
        altered = copy.deepcopy(self.model)
        altered['services']['core']['volumes'].append({'type': 'volume', 'source': 'waf-audit', 'target': '/spool'})
        with self.assertRaises(AssertionError):
            policy.validate(altered)

    def test_store_network_cannot_lose_internal_flag(self):
        altered = copy.deepcopy(self.model)
        altered['networks']['core-data']['internal'] = False
        with self.assertRaises(AssertionError):
            policy.validate(altered)


class DiscoveryOverlay(unittest.TestCase):
    """ADR-036: the optional Consul registry joins only its private discovery network."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as state:
            cls.model = policy.configuration(
                state, project='discovery-config', profiles=('tools', 'cold-spare'),
                overlays=('infra/local/compose.ssr-cold-spare.yaml', policy.DISCOVERY_OVERLAY))

    def test_overlay_preserves_boundaries(self):
        policy.validate(self.model)
        members = {name for name, service in self.model['services'].items()
                   if 'discovery' in policy.networks(service)}
        self.assertEqual(members, policy.DISCOVERY | {'web-spare'})
        self.assertIs(self.model['networks']['discovery'].get('internal'), True)
        for name in policy.REGISTRY:
            self.assertFalse(self.model['services'][name].get('ports'), name)

    def test_ssr_reads_with_its_own_token_and_no_fixed_screen_upstream(self):
        for name in ('web', 'web-spare'):
            service = self.model['services'][name]
            self.assertEqual(policy.networks(service), {'presentation', 'discovery'})
            environment = service['environment']
            self.assertEqual(environment['WEB_GATEWAY_UPSTREAM'], '')
            self.assertEqual(environment['WEB_GATEWAY_DISCOVERY_URL'], 'https://consul:8501')
            self.assertEqual(environment['WEB_GATEWAY_DISCOVERY_TARGETS'], 'gateway:8097,gateway-2:8097')
            mounts = {volume['target']: volume['source'] for volume in self.model['services'][name]['volumes']}
            self.assertTrue(mounts['/run/secrets/consul-ssr.token'].endswith('consul-ssr.token'))
            self.assertNotIn('/run/secrets/consul-registrar.token', mounts)
            self.assertNotIn('/run/secrets/consul-management.token', mounts)

    def test_registry_cannot_join_another_zone_or_publish_its_api(self):
        for name in policy.REGISTRY:
            for network in ('default', 'gateway-ingress', 'core-data'):
                altered = copy.deepcopy(self.model)
                altered['services'][name]['networks'][network] = {}
                with self.subTest(service=name, network=network), self.assertRaises(AssertionError):
                    policy.validate(altered)
        altered = copy.deepcopy(self.model)
        altered['services']['consul']['ports'] = [{'target': 8501, 'published': '8501'}]
        with self.assertRaises(AssertionError):
            policy.validate(altered)

    def test_other_services_cannot_reach_the_registry(self):
        for name in ('core', 'proxy', 'vod', 'chat'):
            altered = copy.deepcopy(self.model)
            altered['services'][name]['networks']['discovery'] = {}
            with self.subTest(service=name), self.assertRaises(AssertionError):
                policy.validate(altered)

    def test_discovery_network_cannot_lose_internal_flag(self):
        altered = copy.deepcopy(self.model)
        altered['networks']['discovery']['internal'] = False
        with self.assertRaises(AssertionError):
            policy.validate(altered)
