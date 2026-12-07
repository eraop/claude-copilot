from contextlib import contextmanager
import http.client
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


OUTPUTS = Path(__file__).resolve().parents[1] / "outputs"
sys.path.insert(0, str(OUTPUTS))
import claude_copilot as gateway


PAT = "github_pat_test_only"
MODEL = "claude-sonnet-4.6"
DESKTOP_MODEL = "claude-sonnet-4-6"


class DesktopGatewayTest(unittest.TestCase):
    def test_catalog_uses_copilot_reasoning_capabilities(self):
        @contextmanager
        def upstream(*_):
            entries = [{
                "id": MODEL, "name": "Sonnet 4.6", "supported_endpoints": [gateway.MESSAGES],
                "capabilities": {"supports": {
                    "reasoning_effort": ["max", "n/a", "low"], "adaptive_thinking": True,
                }},
            }]
            response = io.BytesIO(json.dumps({"data": entries}).encode())
            response.status = 200
            yield response

        with patch.object(gateway, "copilot_request", upstream):
            entry = gateway.load_model_catalog(PAT, "test")[MODEL]
            self.assertEqual(entry.effort_levels, ("low", "max"))
            self.assertEqual(entry.adaptive_thinking, "optional")
            self.assertEqual(gateway.load_models(PAT, "test"), {MODEL: "Sonnet 4.6"})

    def test_worker_reuses_private_credentials_and_reports_port_conflict(self):
        with socket.socket() as probe:
            probe.bind((gateway.HOST, 0))
            test_port = probe.getsockname()[1]
        startup = """
import sys
sys.path.insert(0, sys.argv[1])
import claude_copilot as gateway
gateway.DESKTOP_PORT = int(sys.argv[2])
def unexpected_catalog_request(*args):
    raise AssertionError("The desktop worker must reuse the initialized catalog")
gateway.copilot_request = unexpected_catalog_request
raise SystemExit(gateway.gateway_worker(sys.argv[3]))
"""
        models = {
            "claude-sonnet-5": {"name": "Sonnet 5", "effort_levels": [], "adaptive_thinking": "unsupported"},
            MODEL: {"name": "Sonnet 4.6 模型", "effort_levels": ["low", "medium", "high"],
                    "adaptive_thinking": "optional"},
        }

        @contextmanager
        def worker(directory, effort="medium", **overrides):
            request = json.dumps({
                "desktop": True, "token": PAT, "model": MODEL, "effort": effort, "models": models, **overrides,
            }, ensure_ascii=False) + "\n"
            with subprocess.Popen(
                [sys.executable, "-B", "-c", startup, str(OUTPUTS), str(test_port), directory],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
            ) as process:
                try:
                    process.stdin.write(request)
                    process.stdin.flush()
                    yield json.loads(process.stdout.readline())
                finally:
                    process.stdin.close()
                    process.wait(timeout=5)

        keys = []
        for effort in ("medium", ""):
            with tempfile.TemporaryDirectory() as directory, worker(directory, effort) as ready:
                address = f"http://127.0.0.1:{test_port}"
                self.assertEqual(ready, {
                    "type": "ready", "base_url": address, "model": DESKTOP_MODEL, "effort": effort,
                })
                settings = Path(directory) / "settings.json"
                self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
                contents = settings.read_text()
                self.assertNotIn(PAT, contents)
                keys.append(json.loads(contents)["env"]["ANTHROPIC_AUTH_TOKEN"])
                connection = http.client.HTTPConnection(gateway.HOST, test_port, timeout=2)
                try:
                    connection.request("GET", "/v1/models", headers={"Authorization": "Bearer " + keys[-1]})
                    with connection.getresponse() as response:
                        self.assertEqual(response.status, 200)
                        first = json.load(response)["data"][0]
                        self.assertEqual((first["id"], first["display_name"]), (DESKTOP_MODEL, models[MODEL]["name"]))
                finally:
                    connection.close()
                with tempfile.TemporaryDirectory() as other, worker(other) as conflict:
                    self.assertEqual(conflict["type"], "error")
                    self.assertIn(str(test_port), conflict["message"])
        self.assertRegex(keys[0], gateway.SESSION_KEY)
        self.assertEqual(keys[0], keys[1])
        with tempfile.TemporaryDirectory() as directory, worker(directory, effort="xhigh") as error:
            self.assertEqual(error["type"], "error")
            self.assertIn("xhigh", error["message"])
        with tempfile.TemporaryDirectory() as directory, worker(directory, models={}) as error:
            self.assertEqual(error["type"], "error")
            self.assertIn("Initialize", error["message"])
        malformed = {MODEL: dict(models[MODEL], adaptive_thinking=True)}
        with tempfile.TemporaryDirectory() as directory, worker(directory, models=malformed) as error:
            self.assertEqual(error["type"], "error")
            self.assertIn("gateway configuration", error["message"])

    def test_desktop_model_discovery_and_native_cli_compatibility(self):
        requests = []

        @contextmanager
        def upstream(token, interaction_id, method, path, body, headers):
            requests.append((token, method, path, json.loads(body)))
            yield type("Response", (), {"status": 204, "getheaders": lambda _: []})()

        catalog = {
            "claude-opus-4.8": gateway.CopilotModel("Opus 4.8", ("low", "high"), "adaptive_only"),
            "claude-haiku-4.5": gateway.CopilotModel("Haiku 4.5"),
            MODEL: gateway.CopilotModel("Sonnet 4.6", ("low", "high"), "optional"),
        }
        for desktop, effort in ((True, "low"), (True, ""), (False, "")):
            models = catalog if desktop else {model: entry.name for model, entry in catalog.items()}
            advertised = DESKTOP_MODEL if desktop else MODEL
            with patch.object(gateway, "copilot_request", upstream), patch.object(
                gateway, "DESKTOP_PORT", 0,
            ), gateway.Gateway(
                PAT, "test", models, desktop=desktop, default_model=MODEL, effort=effort,
            ) as server:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                connection = http.client.HTTPConnection(*server.server_address, timeout=2)
                try:
                    connection.request("GET", "/v1/models", headers={"Authorization": "Bearer " + PAT})
                    self.assertEqual(connection.getresponse().status, 401)
                    connection.close()
                    headers = {"Authorization": "Bearer " + server.key}
                    connection.request("GET", "/v1/models", headers=headers)
                    with connection.getresponse() as response:
                        discovery = json.load(response)
                    self.assertEqual(len(discovery["data"]), 3)
                    entry = discovery["data"][0 if desktop else -1]
                    self.assertEqual(entry["id"], advertised)
                    if desktop:
                        self.assertEqual(entry["anthropic_family_tier"], "sonnet")
                        self.assertTrue(entry["is_family_default"])
                        self.assertEqual(discovery["first_id"], advertised)
                    body = {
                        "model": advertised, "thinking": {"type": "enabled", "budget_tokens": 1024},
                        "output_config": {"effort": "high", "format": {"type": "json_schema"}},
                    }
                    cases = [(gateway.MESSAGES, body, MODEL, effort), (gateway.TOKEN_COUNT, body, MODEL, "")]
                    if desktop:
                        for identifier in ("opus", "claude-opus-4-8-20261106[1m]"):
                            alternate = dict(body, model=identifier, thinking={"type": "disabled"})
                            cases.append((gateway.MESSAGES, alternate, "claude-opus-4.8", effort))
                        cases.append((gateway.MESSAGES, dict(body, model="haiku"), "claude-haiku-4.5", ""))
                    for path, payload, actual_model, actual_effort in cases:
                        connection.request("POST", path, json.dumps(payload), headers)
                        with connection.getresponse() as response:
                            self.assertEqual(response.status, 204)
                        token, method, upstream_path, received = requests.pop()
                        self.assertEqual((token, method, upstream_path), (PAT, "POST", path))
                        expected = dict(payload, model=actual_model)
                        if actual_effort:
                            expected["output_config"] = dict(payload["output_config"], effort=actual_effort)
                            expected["thinking"] = {"type": "adaptive"}
                        self.assertEqual(received, expected)
                finally:
                    connection.close()
                    server.shutdown()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
