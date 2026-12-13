import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('segmentation_runner', Path(__file__).with_name('run.py'))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class SegmentationFixture(unittest.TestCase):
    def test_ports_cover_the_merged_compose_services(self):
        with tempfile.TemporaryDirectory() as state:
            model = runner.policy.configuration(state)
        self.assertEqual(set(model['services']), set(runner.PORTS))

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
