import tempfile
import unittest
from pathlib import Path

import center
from fastapi.testclient import TestClient


class BatchReservationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        center.META_PATH = Path(self.temp_dir.name) / "meta.json"
        center.ADMIN_TOKEN = "admin-token"
        center.SHARED_INGEST_TOKEN = "reporter-token"
        center.NODE_TOKENS = {}
        center.nodes_storage.clear()
        center.history_storage.clear()
        center.meta_storage.clear()
        center.meta_storage.update({"aliases": {}, "occupancy": {}, "reservations": {}})
        self.client = TestClient(center.app)

    def post_batch(self, gpu_indices, start="2026-06-24T10:00:00Z", end="2026-06-24T12:00:00Z"):
        return self.client.post(
            "/api/meta/reservations/test-node/batch",
            headers={"X-GPU-Hub-Admin-Token": "admin-token"},
            json={
                "gpu_indices": gpu_indices,
                "start": start,
                "end": end,
                "user": "moli",
                "purpose": "batch test",
            },
        )

    def ingest_test_node(self):
        return self.client.post(
            "/api/ingest",
            headers={"Authorization": "Bearer reporter-token"},
            json={
                "node_id": "test-node",
                "hostname": "test-node.local",
                "data": {
                    "gpus": {
                        "0": {
                            "name": "Demo GPU",
                            "utilization": 12,
                            "memory_used": 1024,
                            "memory_total": 24576,
                            "temperature": 45,
                            "power_draw": 90,
                        }
                    }
                },
            },
        )

    def test_batch_reservation_creates_one_reservation_per_gpu(self):
        response = self.post_batch(["0", "1"])

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["gpu_indices"], ["0", "1"])
        self.assertEqual(set(body["reservations"].keys()), {"0", "1"})
        self.assertEqual(
            set(center.meta_storage["reservations"]["test-node"].keys()),
            {"0", "1"},
        )
        self.assertEqual(center.meta_storage["reservations"]["test-node"]["0"][0]["user"], "moli")
        self.assertEqual(center.meta_storage["reservations"]["test-node"]["1"][0]["purpose"], "batch test")

    def test_batch_reservation_conflict_does_not_write_partial_results(self):
        first = self.post_batch(["0"])
        self.assertEqual(first.status_code, 200)

        response = self.post_batch(["0", "1"], start="2026-06-24T11:00:00Z", end="2026-06-24T13:00:00Z")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["gpu_idx"], "0")
        self.assertNotIn("1", center.meta_storage["reservations"]["test-node"])

    def test_batch_delete_removes_selected_reservations_from_multiple_gpus(self):
        created = self.post_batch(["0", "1"]).json()["reservations"]

        response = self.client.post(
            "/api/meta/reservations/test-node/batch-delete",
            headers={"X-GPU-Hub-Admin-Token": "admin-token"},
            json={
                "items": [
                    {"gpu_idx": "0", "reservation_id": created["0"]["id"]},
                    {"gpu_idx": "1", "reservation_id": created["1"]["id"]},
                ]
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["deleted_count"], 2)
        self.assertNotIn("test-node", center.meta_storage["reservations"])

    def test_reservations_remain_visible_after_server_restart_snapshot_reload(self):
        ingest = self.ingest_test_node()
        self.assertEqual(ingest.status_code, 200)
        reserve = self.post_batch(["0"])
        self.assertEqual(reserve.status_code, 200)

        center.nodes_storage.clear()
        center.history_storage.clear()
        center.meta_storage.clear()
        center.meta_storage.update(center._load_meta())

        response = self.client.get("/api/nodes")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIn("test-node", body)
        self.assertEqual(body["test-node"]["status"], "offline")
        self.assertEqual(body["test-node"]["gpu_reservations"]["0"][0]["user"], "moli")


if __name__ == "__main__":
    unittest.main()
