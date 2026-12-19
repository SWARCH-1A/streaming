import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('segmentation_runner', Path(__file__).with_name('run.py'))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class SegmentationFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as state:
            cls.base = runner.policy.configuration(state)
        with tempfile.TemporaryDirectory() as state:
            cls.p4 = runner.policy.configuration(state, project='segmentation-p4', overlays=runner.P4_OVERLAYS,
                                                 profiles=runner.P4_PROFILES)

    def test_ports_cover_the_merged_compose_services(self):
        # The P4 model is the base model plus the cold spare and the Consul registry.
        self.assertEqual(set(self.p4['services']), set(runner.PORTS))
        self.assertEqual(set(runner.PORTS) - set(self.base['services']),
                         {'web-spare', 'consul', 'discovery-provision', 'discovery-registrar'})

    def test_required_dependencies_share_a_network(self):
        for model in (self.base, self.p4):
            services = model['services']
            for source, target, port in runner.dependencies(services):
                with self.subTest(edge=f'{source}->{target}:{port}'):
                    self.assertIn(source, services)
                    self.assertIn(target, services)
                    self.assertTrue(runner.policy.networks(services[source]) & runner.policy.networks(services[target]))

    def test_p4_edges_only_with_their_profiles(self):
        base = runner.dependencies(self.base['services'])
        p4 = runner.dependencies(self.p4['services'])
        self.assertFalse({source for source, _, _ in base} & {'web-spare', 'consul'})
        self.assertFalse({target for _, target, _ in base} & {'web-spare', 'consul'})
        for edge in (('web', 'consul', 8501), ('web-spare', 'consul', 8501), ('discovery-registrar', 'consul', 8501),
                     ('consul', 'gateway', 8097), ('consul', 'gateway-2', 8097),
                     ('web-spare', 'gateway-2', 8097), ('gateway', 'web-spare', 3443)):
            self.assertIn(edge, p4)

    def test_auxiliary_bridges_span_multiple_ipam_blocks(self):
        roots = ('192.168.240.0/24', '192.168.241.0/24')
        with patch.object(runner, 'unused_subnet', side_effect=roots) as allocate:
            subnets = runner.fixture_bridge_subnets(17, ('192.168.254.0/24',))

        self.assertEqual(len(subnets), 17)
        self.assertEqual(len(set(subnets)), 17)
        self.assertTrue(all(runner.ipaddress.ip_network(item).prefixlen == 28 for item in subnets))
        self.assertTrue(all(runner.ipaddress.ip_network(item).subnet_of(runner.ipaddress.ip_network(root))
                            for item, root in zip(subnets[:16], [roots[0]] * 16)))
        self.assertTrue(runner.ipaddress.ip_network(subnets[-1]).subnet_of(runner.ipaddress.ip_network(roots[1])))
        self.assertEqual(allocate.call_count, 2)
        self.assertIn(roots[0], allocate.call_args_list[1].args[0])


if __name__ == '__main__':
    unittest.main()
