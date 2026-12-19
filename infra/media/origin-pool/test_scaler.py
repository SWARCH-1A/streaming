import unittest

from scaler import ORIGINS_PATH, Scaler


class Kube:
    def __init__(self, replicas):
        self.replicas = replicas
        self.ready = replicas
        self.resizes = []

    def call(self, path, method="GET", body=None):
        if method == "PATCH":
            self.assert_version(body)
            self.replicas = body["spec"]["replicas"]
            self.resizes.append(self.replicas)
        if path.endswith("/scale"):
            return {
                "metadata": {"resourceVersion": "17"},
                "spec": {"replicas": self.replicas},
                "status": {"replicas": self.ready},
            }
        return {"status": {"readyReplicas": self.ready}}

    @staticmethod
    def assert_version(body):
        assert body["metadata"]["resourceVersion"] == "17"


class Live:
    def __init__(self, active):
        self.origin = [
            {"id": f"media-{i}", "ready": i == 0, "capacity": 5,
             "active": n, "accepting": True}
            for i, n in enumerate(active)
        ]

    def call(self, path, method="GET", body=None):
        if path != ORIGINS_PATH:
            node = next(node for node in self.origin if path.endswith("/" + node["id"]))
            node["accepting"] = body["accepting"]
            return None
        return {"maxSessions": 10, "origins": self.origin}


class OriginScalerTest(unittest.TestCase):
    def test_expands_on_active_sessions_and_waits_for_readiness(self):
        kube, live = Kube(1), Live([4, 0, 0])
        scaler = Scaler(kube, live, "/media", ["media-0", "media-1", "media-2"], 1, 1, 30)
        scaler.step(0)
        scaler.step(5)
        self.assertEqual(kube.resizes, [2])
        kube.ready = 2
        live.origin[1]["ready"] = True
        scaler.step(10)
        self.assertEqual(kube.resizes, [2])

    def test_tail_drains_publisher_before_removal(self):
        kube, live = Kube(2), Live([0, 1])
        live.origin[1]["ready"] = True
        scaler = Scaler(kube, live, "/media", ["media-0", "media-1"], 1, 1, 30)
        scaler.step(0)
        scaler.step(30)
        self.assertFalse(live.origin[1]["accepting"])
        scaler.step(35)
        scaler.step(40)
        self.assertEqual(kube.resizes, [])
        live.origin[1]["active"] = 0
        scaler.step(45)
        scaler.step(74)
        self.assertEqual(kube.resizes, [])
        scaler.step(75)
        self.assertEqual(kube.resizes, [1])

    def test_peak_cancels_drain(self):
        kube, live = Kube(2), Live([0, 0])
        live.origin[1]["ready"] = True
        scaler = Scaler(kube, live, "/media", ["media-0", "media-1"], 1, 1, 30)
        scaler.step(0)
        scaler.step(30)
        live.origin[0]["active"] = 4
        scaler.step(35)
        self.assertTrue(live.origin[1]["accepting"])
        self.assertEqual(kube.resizes, [])


if __name__ == "__main__":
    unittest.main()
