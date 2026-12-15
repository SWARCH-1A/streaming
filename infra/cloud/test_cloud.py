import io
import ipaddress
import json
from pathlib import Path
import tarfile
import unittest

from deploy import code_archive, edge_dynamic_range, validate_topology, worker_state, STATE
from media_router import reconcile


class CloudStateTests(unittest.TestCase):
    def test_overlay_reservations_do_not_take_fixed_edge_addresses(self):
        dynamic = ipaddress.ip_network(edge_dynamic_range("192.168.241.0/24"))
        for host in (2, 3, 4):
            self.assertNotIn(ipaddress.ip_address(f"192.168.241.{host}"), dynamic)
        self.assertTrue(dynamic.subnet_of(ipaddress.ip_network("192.168.241.0/24")))

    def test_sync_excludes_operator_keys_state_and_terraform(self):
        with tarfile.open(fileobj=io.BytesIO(code_archive())) as archive:
            names = archive.getnames()
        self.assertTrue(any(name.endswith("deploy.py") for name in names))
        self.assertFalse(any(part in {".state", "terraform", "__pycache__"}
                             for name in names for part in Path(name).parts))

    def test_worker_gets_only_its_credentials_and_preserves_origin_inventory(self):
        origins = '[{"id":"media-origin-0","controlUrl":"https://media-server:9997"}]'
        environment = ("P1_STATE=" + STATE + "\nSTREAMING_MEDIA_ORIGINS=" + origins +
                       "\nMEDIA_AUTH_TOKEN=owned-token-012345678901234567890123456789\n" +
                       "OTHER_TOKEN=not-owned-012345678901234567890123456789\n")
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w:gz") as archive:
            for name, data in {"environment.env": environment, "ca.crt": "public", "ca.key": "private",
                               "streaming.key": "own-key", "other.key": "other-key"}.items():
                data = data.encode()
                item = tarfile.TarInfo(".state-local/" + name)
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))
        stream.seek(0)
        model = {"services": {"live": {"environment": {"STREAMING_MEDIA_ORIGINS": origins,
                   "MEDIA_AUTH_TOKEN": "owned-token-012345678901234567890123456789"},
                   "volumes": [{"type": "bind", "source": STATE + "/streaming.key"}]}}}
        with tarfile.open(fileobj=stream) as archive:
            result, _ = worker_state(archive, model, ["live"])
        with tarfile.open(fileobj=io.BytesIO(result)) as archive:
            names = set(archive.getnames())
            self.assertNotIn(".state-local/ca.key", names)
            self.assertNotIn(".state-local/other.key", names)
            self.assertIn(".state-local/streaming.key", names)
            env = archive.extractfile(".state-local/environment.env").read().decode()
        self.assertIn("STREAMING_MEDIA_ORIGINS=" + origins, env)
        self.assertIn("OTHER_TOKEN=/unused-on-this-node", env)
        self.assertIn("MEDIA_AUTH_TOKEN=owned-token-", env)

    def test_shared_recording_volume_rejects_split_hosts(self):
        topology = json.loads((Path(__file__).parent / "topology.json").read_text())
        validate_topology(topology)
        topology["nodes"]["media"]["services"].remove("media-recorder")
        topology["nodes"][topology["builder"]]["services"].append("media-recorder")
        with self.assertRaisesRegex(ValueError, "co-location"):
            validate_topology(topology)


class MediaRouterTests(unittest.TestCase):
    def test_live_drain_and_failed_health_block_new_assignments(self):
        calls = []
        reconcile([{"id": "media-origin-0", "ready": True, "accepting": False},
                   {"id": "media-origin-1", "ready": False, "accepting": True}],
                  lambda *args: calls.append(args))
        self.assertEqual(calls, [("media-origin-0", "drain"), ("media-origin-1", "drain")])
        calls.clear()
        reconcile([{"id": "media-origin-0", "ready": True, "accepting": True},
                   {"id": "media-origin-1", "ready": True, "accepting": True}],
                  lambda *args: calls.append(args))
        self.assertEqual(calls, [("media-origin-0", "ready"), ("media-origin-1", "ready")])

    def test_inventory_mismatch_never_enables_an_unverified_origin(self):
        calls = []
        with self.assertRaisesRegex(ValueError, "inventories differ"):
            reconcile([{"id": "media-origin-0", "ready": True, "accepting": True}],
                      lambda *args: calls.append(args))
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
