from pathlib import Path
import re
import unittest


CONFIG = Path(__file__).with_name('haproxy.cfg').read_text()


class BrokerLoadBalancerConfig(unittest.TestCase):
    def test_amqp_and_management_backends_refresh_container_dns(self):
        resolver = re.search(r'(?ms)^resolvers docker\n(.*?)(?=^\S|\Z)', CONFIG)
        self.assertIsNotNone(resolver)
        self.assertIn('nameserver docker 127.0.0.11:53', resolver.group(1))
        self.assertIn('hold valid 5s', resolver.group(1))

        for backend, port in (('rabbitmq_nodes', 5671), ('rabbitmq_management_nodes', 15671)):
            with self.subTest(backend=backend):
                section = re.search(rf'(?ms)^backend {backend}\n(.*?)(?=^\S|\Z)', CONFIG)
                self.assertIsNotNone(section)
                for node in ('broker-1', 'broker-2', 'broker-3'):
                    expected = f'server {node} {node}:{port} check resolvers docker init-addr libc,none'
                    self.assertIn(expected, section.group(1))


if __name__ == '__main__':
    unittest.main()
