import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from night_watch.main import create_app
from scripts.model_worker import socket_url


class RelayTests(unittest.TestCase):
    def test_worker_requires_https_off_loopback(self):
        with self.assertRaises(ValueError):
            socket_url("http://example.test")
        self.assertEqual(socket_url("https://example.test/"), "wss://example.test/model-relay")

    def test_only_one_authenticated_worker(self):
        token = "test" * 12
        with patch.dict("os.environ", {"MODEL_TRANSPORT":"relay","MODEL_RELAY_TOKEN":token}):
            with TestClient(create_app()) as client:
                with self.assertRaises(WebSocketDisconnect):
                    with client.websocket_connect("/model-relay"):
                        pass
                headers = {"Authorization": "Bearer " + token}
                with client.websocket_connect("/model-relay", headers=headers) as worker:
                    self.assertEqual(worker.receive_json(), {"ready":True})
                    with self.assertRaises(WebSocketDisconnect):
                        with client.websocket_connect("/model-relay", headers=headers):
                            pass
