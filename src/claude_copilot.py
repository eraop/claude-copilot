#!/usr/bin/env python3
"""Launch Claude Code with a loopback gateway to GitHub Copilot's Messages API."""

import argparse
import base64
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import getpass
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import uuid
import warnings


HOST = "127.0.0.1"
DESKTOP_PORT = 52847
UPSTREAM = "api.githubcopilot.com"
MESSAGES = "/v1/messages"
TOKEN_COUNT = MESSAGES + "/count_tokens"
MAX_BODY = 32 * 1024 * 1024
MAX_CATALOG = 4 * 1024 * 1024
MODEL_ID = re.compile(r"claude-[a-z0-9][a-z0-9.-]{0,99}\Z")
MODEL_FAMILIES = ("sonnet", "opus", "haiku", "fable")
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
ADAPTIVE_THINKING = ("unsupported", "optional", "required", "adaptive_only")
MODEL_DATE_SUFFIX = re.compile(r"-[0-9]{8}\Z")
PAT = re.compile(r"github_pat_[A-Za-z0-9_]+\Z")
SESSION_ADDRESS = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})\Z")
SESSION_KEY = re.compile(r"[A-Za-z0-9_-]{43}\Z")
MAX_SESSION = 8192
MAX_WORKER_REQUEST = 2 * MAX_CATALOG + MAX_SESSION
IO_ERRORS = (OSError, http.client.HTTPException)
RESPONSE_HEADERS = {
    "content-type", "content-encoding", "retry-after", "x-should-retry",
    "request-id", "x-request-id",
}


class GatewayError(Exception):
    pass


@dataclass(frozen=True)
class CopilotModel:
    name: str
    effort_levels: tuple[str, ...] = ()
    adaptive_thinking: str = "unsupported"


class TransportFailure(OSError):
    messages = {
        "tls": "Could not verify the GitHub Copilot HTTPS certificate. Check macOS certificate trust settings.",
        "dns": "Could not resolve api.githubcopilot.com. Check DNS or your network connection.",
        "timeout": "The GitHub Copilot connection timed out. Check your network connection.",
        "network": "The GitHub Copilot HTTPS connection was interrupted. Try again.",
    }

    def __init__(self, kind):
        super().__init__(self.messages.get(kind, self.messages["network"]))


class NativeResponse:
    def __init__(self, process, metadata):
        self.process = process
        self.status = metadata["status"]
        self.headers = metadata["headers"]
        self.length = None

    def getheaders(self):
        return self.headers

    def read(self, size):
        data = self.process.stdout.read(size)
        if len(data) < size and self.process.wait() != 0:
            raise TransportFailure("network")
        return data

    def read1(self, size):
        data = self.process.stdout.read1(size)
        if not data and self.process.wait() != 0:
            raise TransportFailure("network")
        return data


def bundled_transport():
    resources = Path(__file__).resolve().parent
    if (resources.name, resources.parent.name, resources.parent.parent.suffix) == (
        "Resources", "Contents", ".app",
    ):
        return resources.parent / "Helpers" / "CopilotTransport"
    return None


@contextmanager
def native_request(executable, method, path, headers, body):
    # Send credentials on an anonymous pipe, separately from argv and the environment.
    env = os.environ.copy()
    env.pop("COPILOT_GITHUB_TOKEN", None)
    with subprocess.Popen(
        [str(executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, env=env,
    ) as process:
        try:
            metadata = json.dumps({"method": method, "path": path, "headers": headers}).encode("utf-8")
            process.stdin.write(metadata + b"\n")
            if body:
                process.stdin.write(body)
            process.stdin.close()
            line = process.stdout.readline(65_537)
            try:
                reply = read_object(line)
                if "error" in reply:
                    raise TransportFailure(reply["error"])
                if not isinstance(reply.get("status"), int) or not isinstance(reply.get("headers"), list):
                    raise ValueError("Invalid native HTTPS response")
            except (ValueError, RecursionError) as error:
                raise TransportFailure("network") from error
            yield NativeResponse(process, reply)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()


@contextmanager
def copilot_request(token, interaction_id, method, path, body=None, client_headers=None):
    # The caller selects a fixed endpoint. Local credentials and routing headers stay local.
    headers = {
        "Authorization": "Bearer " + token,
        "Copilot-Integration-Id": "agentic-workflows",
        "X-Interaction-Id": interaction_id,
        "X-Request-Id": str(uuid.uuid4()),
        "User-Agent": "claude-copilot-local/1.0",
        "Accept-Encoding": "identity",
        "Accept": "application/json",
    }
    if method == "GET":
        headers["X-GitHub-Api-Version"] = "2026-07-01"
    else:
        headers.update({
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Anthropic-Version": "2023-06-01",
        })
        if client_headers is not None:
            for name in ("Anthropic-Version", "Anthropic-Beta"):
                values = client_headers.get_all(name, [])
                if values:
                    headers[name] = ", ".join(values)

    try:
        native = bundled_transport()
        if native is not None:
            with native_request(native, method, path, headers, body) as response:
                yield response
            return

        # The standalone script uses Python's verified TLS context.
        connection = http.client.HTTPSConnection(UPSTREAM, timeout=180)
        try:
            connection.request(method, path, body=body, headers=headers)
            with connection.getresponse() as response:
                yield response
        finally:
            connection.close()
    except TransportFailure:
        raise
    except ssl.SSLCertVerificationError as error:
        raise TransportFailure("tls") from error
    except socket.gaierror as error:
        raise TransportFailure("dns") from error
    except TimeoutError as error:
        raise TransportFailure("timeout") from error
    except IO_ERRORS as error:
        raise TransportFailure("network") from error


def read_object(raw):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    return data


def load_model_catalog(token, interaction_id):
    with copilot_request(token, interaction_id, "GET", "/models") as response:
        status = response.status
        if status == 401:
            raise GatewayError(
                "GitHub rejected the token (HTTP 401). It may be invalid, expired, or revoked. "
                "Enter a valid token and try again."
            )
        if status in (403, 429):
            headers = {name.lower(): value for name, value in response.getheaders()}
            if status == 429 or "retry-after" in headers or headers.get("x-ratelimit-remaining") == "0":
                raise GatewayError("GitHub Copilot is rate limiting requests. Wait and try again.")
            raise GatewayError(
                "GitHub Copilot denied access (HTTP 403). "
                "Check Copilot Requests permission, your Copilot plan, and organization policy."
            )
        if status != 200:
            raise GatewayError(f"The Copilot model catalog returned HTTP {status}. Check your connection and try again.")
        raw = response.read(MAX_CATALOG + 1)
    try:
        if len(raw) > MAX_CATALOG:
            raise ValueError("Model catalog too large")
        entries = read_object(raw).get("data")
        if not isinstance(entries, list):
            raise ValueError("Missing model catalog")
    except (ValueError, RecursionError) as error:
        raise GatewayError("Could not read the Copilot model catalog.") from error

    models = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        model = entry.get("id")
        endpoints = entry.get("supported_endpoints")
        policy = entry.get("policy")
        if (
            not isinstance(model, str)
            or not MODEL_ID.fullmatch(model)
            or entry.get("model_picker_enabled") is False
            or isinstance(endpoints, list) and MESSAGES not in endpoints
            or isinstance(policy, dict) and policy.get("state") == "disabled"
        ):
            continue
        name = entry.get("name")
        capabilities = entry.get("capabilities")
        supports = capabilities.get("supports") if isinstance(capabilities, dict) else None
        supports = supports if isinstance(supports, dict) else {}
        declared_levels = supports.get("reasoning_effort")
        levels = tuple(level for level in EFFORT_LEVELS if level in declared_levels) if isinstance(declared_levels, list) else ()
        adaptive = supports.get("adaptive_thinking")
        if adaptive is True:
            adaptive = "optional"
        if adaptive not in ADAPTIVE_THINKING:
            adaptive = "unsupported"
        models[model] = CopilotModel(name if isinstance(name, str) and name else model, levels, adaptive)
    if not models:
        raise GatewayError("Copilot did not list any Claude models that support the Messages API.")
    return models


def load_models(token, interaction_id):
    return {model: entry.name for model, entry in load_model_catalog(token, interaction_id).items()}


def select_model(models):
    for family in MODEL_FAMILIES:
        candidates = [model for model in models if model.startswith(f"claude-{family}-")]
        if candidates:
            return max(candidates, key=lambda model: tuple(map(int, re.findall(r"\d+", model))))
    return next(iter(models))


def apply_effort(request, effort, adaptive_thinking):
    output = request.get("output_config")
    if output is None:
        output = {}
    if not isinstance(output, dict):
        raise ValueError("Expected an output_config object")
    output["effort"] = effort
    request["output_config"] = output

    if adaptive_thinking == "unsupported":
        return
    thinking = request.get("thinking")
    thinking_type = thinking.get("type") if isinstance(thinking, dict) else None
    tool_choice = request.get("tool_choice")
    forces_tool = isinstance(tool_choice, dict) and tool_choice.get("type") in ("tool", "any")
    if forces_tool:
        return
    # Adaptive thinking uses effort instead of a fixed token budget.
    if (
        thinking is None
        or thinking_type in ("enabled", "disabled")
        or thinking_type == "between_tools" and (
            effort in ("xhigh", "max") or adaptive_thinking == "adaptive_only"
        )
    ):
        thinking = thinking if isinstance(thinking, dict) else {}
        thinking.pop("budget_tokens", None)
        thinking["type"] = "adaptive"
        request["thinking"] = thinking


class Gateway(ThreadingHTTPServer):
    allow_reuse_port = False

    def __init__(self, token, interaction_id, models, *, desktop=False, default_model="", effort=""):
        try:
            super().__init__((HOST, DESKTOP_PORT if desktop else 0), Handler)
        except OSError as error:
            if desktop and error.errno == errno.EADDRINUSE:
                raise GatewayError(
                    f"Local port {DESKTOP_PORT} is in use. Close the other app or gateway and try again."
                ) from error
            raise
        self.token = token
        self.interaction_id = interaction_id
        self.models = models
        self.desktop = desktop
        self.default_model = (default_model or select_model(models)) if desktop else ""
        self.effort = effort if desktop else ""
        self.model_routes = {model: model for model in models}
        self.family_defaults = {}
        if desktop:
            self.key = desktop_key(token)
            self.model_routes = {}
            for model in models:
                alias = model.replace(".", "-")
                if alias == model or alias not in self.model_routes:
                    self.model_routes[alias] = model
            self.default_alias = self.default_model.replace(".", "-")
            self.model_routes[self.default_alias] = self.default_model
            for family in MODEL_FAMILIES:
                aliases = [alias for alias in self.model_routes if alias.startswith(f"claude-{family}-")]
                if aliases:
                    preferred = self.default_alias if self.default_alias in aliases else select_model(aliases)
                    self.family_defaults[family] = preferred
        else:
            self.key = secrets.token_urlsafe(32)
        self.authority = f"{HOST}:{self.server_port}"

    def model_catalog(self):
        data = [
            {"id": alias, "display_name": self.models[model].name if self.desktop else self.models[model],
             "type": "model"}
            for alias, model in self.model_routes.items()
        ]
        if self.desktop:
            data.sort(key=lambda entry: entry["id"] != self.default_alias)
            for entry in data:
                family = entry["id"].split("-", 2)[1]
                if family in self.family_defaults:
                    entry["anthropic_family_tier"] = family
                    if entry["id"] == self.family_defaults[family]:
                        entry["is_family_default"] = True
        return data

    def resolve_model(self, model):
        if not isinstance(model, str):
            return None
        if model in self.model_routes or not self.desktop:
            return self.model_routes.get(model)
        if model in self.models:
            return model
        alias = model.removesuffix("[1m]")
        if alias == "default":
            return self.default_model
        family = alias.removeprefix("claude-")
        if family in self.family_defaults:
            return self.model_routes[self.family_defaults[family]]
        alias = alias.replace(".", "-")
        return self.model_routes.get(alias) or self.model_routes.get(MODEL_DATE_SUFFIX.sub("", alias))

    def handle_error(self, request, client_address):
        print("A local gateway connection failed.", file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 20

    def log_message(self, format, *args):
        pass

    def do_HEAD(self):
        if not self.check_origin():
            return
        if self.path == "/api/hello":
            self.reply(204)
        else:
            self.failure(404, "Not found")

    def do_GET(self):
        if not self.authorized():
            return
        if self.path.partition("?")[0] != "/v1/models":
            self.failure(404, "Not found")
            return
        data = self.server.model_catalog()
        self.reply_json(200, {
            "data": data,
            "has_more": False,
            "first_id": data[0]["id"],
            "last_id": data[-1]["id"],
        })

    def do_POST(self):
        if not self.authorized():
            return
        path = self.path.partition("?")[0]
        if path not in (MESSAGES, TOKEN_COUNT):
            self.failure(404, "Not found")
            return
        body = self.read_body(path)
        if body is None:
            return
        response_started = False
        try:
            with copilot_request(
                self.server.token, self.server.interaction_id, "POST", path, body, self.headers
            ) as response:
                if 300 <= response.status < 400:
                    self.failure(502, "Copilot returned an unexpected redirect", "api_error")
                    return
                response_started = True
                self.relay(response)
        except TransportFailure as error:
            if not response_started:
                self.failure(502, str(error), "api_error")
        except IO_ERRORS:
            if not response_started:
                self.failure(502, "Could not reach GitHub Copilot over HTTPS", "api_error")

    def check_origin(self):
        if self.headers.get_all("Host") != [self.server.authority] or "Origin" in self.headers:
            self.failure(403, "Only local client requests are accepted", "permission_error")
            return False
        return True

    def authorized(self):
        if not self.check_origin():
            return False
        authorization = self.headers.get_all("Authorization", [])
        api_keys = self.headers.get_all("x-api-key", [])
        key = ""
        if len(authorization) == 1:
            scheme, _, supplied = authorization[0].partition(" ")
            if scheme.lower() == "bearer":
                key = supplied
        elif not authorization and len(api_keys) == 1:
            key = api_keys[0]
        if secrets.compare_digest(key.encode("utf-8"), self.server.key.encode("ascii")):
            return True
        self.failure(401, "Invalid local gateway credential", "authentication_error")
        return False

    def read_body(self, path):
        lengths = self.headers.get_all("Content-Length", [])
        if (
            "Transfer-Encoding" in self.headers
            or len(lengths) != 1
            or not re.fullmatch(r"[0-9]{1,9}", lengths[0])
        ):
            self.failure(400, "One valid Content-Length is required")
            return None
        length = int(lengths[0])
        if length > MAX_BODY:
            self.failure(413, "Request exceeds 32 MiB")
            return None
        if self.headers.get("Content-Encoding", "identity").lower() != "identity":
            self.failure(415, "Compressed request bodies are not supported")
            return None
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete request")
            request = read_object(body)
        except (ValueError, RecursionError, OSError):
            self.failure(400, "Expected a complete JSON object")
            return None
        model = request.get("model")
        upstream_model = self.server.resolve_model(model)
        if upstream_model is None:
            self.failure(400, "Select a Claude model from this gateway's model list")
            return None
        effort = ""
        if path == MESSAGES and self.server.effort:
            target = self.server.models[upstream_model]
            if self.server.effort in target.effort_levels:
                effort = self.server.effort
        if not effort and model == upstream_model:
            return body
        request["model"] = upstream_model
        if effort:
            try:
                apply_effort(request, effort, target.adaptive_thinking)
            except ValueError as error:
                self.failure(400, str(error))
                return None
        return json.dumps(request).encode("utf-8")

    def relay(self, response):
        self.close_connection = True
        self.send_response_only(response.status)
        for name, value in response.getheaders():
            lower = name.lower()
            if lower in RESPONSE_HEADERS or lower.startswith("anthropic-ratelimit-"):
                self.send_header(name, value)
        self.send_header("Connection", "close")
        if response.status == 204:
            self.end_headers()
            return
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        # read1 returns available bytes without waiting for a full buffer or SSE event.
        while True:
            chunk = response.read1(16_384)
            if not chunk:
                if response.length:
                    return
                break
            self.wfile.write(f"{len(chunk):x}\r\n".encode("ascii") + chunk + b"\r\n")
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")

    def reply(self, status, body=b""):
        self.close_connection = True
        self.send_response_only(status)
        self.send_header("Connection", "close")
        if status != 204:
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def reply_json(self, status, data):
        self.reply(status, json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def failure(self, status, message, kind="invalid_request_error"):
        self.reply_json(status, {"type": "error", "error": {"type": kind, "message": message}})


def read_token():
    token = os.environ.pop("COPILOT_GITHUB_TOKEN", "").strip()
    if not token and sys.stdin.isatty():
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                token = getpass.getpass("GitHub fine-grained PAT (input hidden): ").strip()
            except getpass.GetPassWarning as error:
                raise GatewayError("Could not read the token securely. Run this command in an interactive terminal.") from error
    if not PAT.fullmatch(token):
        raise GatewayError("Enter a fine-grained PAT with Copilot Requests permission for your GitHub account.")
    return token


def check_inference(token, interaction_id, model):
    body = json.dumps({
        "model": model, "max_tokens": 8,
        "messages": [{"role": "user", "content": "Reply OK."}],
    }).encode("utf-8")
    with copilot_request(token, interaction_id, "POST", MESSAGES, body) as response:
        if response.status != 200:
            raise GatewayError(
                f"Copilot returned HTTP {response.status} for {model}. "
                "Check your token, plan, organization policy, and model permissions."
            )
        try:
            result = read_object(response.read(MAX_CATALOG))
        except (ValueError, RecursionError) as error:
            raise GatewayError("Could not read the Copilot test response.") from error
        if result.get("type") != "message" or not isinstance(result.get("content"), list):
            raise GatewayError("Copilot did not return a valid Anthropic Messages response.")


def desktop_key(token):
    """Derive the Claude Desktop gateway key, which stays valid across restarts without exposing the PAT."""
    digest = hmac.digest(token.encode("ascii"), b"claude-copilot/desktop-gateway/v1", "sha256")
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def gateway_environment(base_url, key, model):
    env = {
        "ANTHROPIC_BASE_URL": base_url,
        "ANTHROPIC_AUTH_TOKEN": key,
        "ANTHROPIC_API_KEY": "",
        "ANTHROPIC_CUSTOM_HEADERS": "",
        "ANTHROPIC_MODEL": model,
        "CLAUDE_CODE_USE_ANTHROPIC_AWS": "0",
        "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD": "0",
        "CLAUDE_CODE_USE_BEDROCK": "0",
        "CLAUDE_CODE_USE_FOUNDRY": "0",
        "CLAUDE_CODE_USE_MANTLE": "0",
        "CLAUDE_CODE_USE_VERTEX": "0",
        "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
    }
    for family in ("SONNET", "OPUS", "HAIKU", "FABLE"):
        env[f"ANTHROPIC_DEFAULT_{family}_MODEL"] = model
    return env


def write_session_settings(directory, gateway_env):
    # Startup needs shell credentials; the private settings file also covers session settings.
    settings = Path(directory) / "settings.json"
    descriptor = os.open(settings, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump({"env": gateway_env}, file)
    return settings


def run_client(claude, settings, gateway_env):
    env = dict(os.environ, **gateway_env)
    env.pop("COPILOT_GITHUB_TOKEN", None)
    for name in ("NO_PROXY", "no_proxy"):
        env[name] = ",".join(filter(None, (env.get(name), HOST)))
    model = gateway_env["ANTHROPIC_MODEL"]
    print(f"Starting Claude Code through the local gateway ({model})", flush=True)
    return subprocess.run(
        [claude, "--model", model, "--settings", str(settings)], env=env, check=False
    ).returncode


def launch(claude, token, interaction_id, models, model):
    with Gateway(token, interaction_id, models) as server, tempfile.TemporaryDirectory(
        prefix="claude-copilot-"
    ) as directory:
        gateway_env = gateway_environment("http://" + server.authority, server.key, model)
        settings = write_session_settings(directory, gateway_env)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            return run_client(claude, settings, gateway_env)
        finally:
            server.shutdown()
            worker.join()


def parse_worker_models(catalog):
    if not isinstance(catalog, dict) or not catalog:
        raise GatewayError("Initialize the GitHub Copilot connection before starting the gateway.")

    models = {}
    for model, entry in catalog.items():
        if not isinstance(model, str) or not MODEL_ID.fullmatch(model) or not isinstance(entry, dict):
            raise ValueError("Invalid worker model")
        name = entry.get("name")
        levels = entry.get("effort_levels")
        adaptive = entry.get("adaptive_thinking")
        if (
            not isinstance(name, str) or not name
            or not isinstance(levels, list) or len(levels) > len(EFFORT_LEVELS)
            or any(level not in EFFORT_LEVELS for level in levels)
            or adaptive not in ADAPTIVE_THINKING
        ):
            raise ValueError("Invalid worker model capabilities")
        name.encode("utf-8")
        models[model] = CopilotModel(name, tuple(levels), adaptive)
    return models


def gateway_worker(directory):
    def send_state(kind, **details):
        print(json.dumps({"type": kind, **details}), flush=True)

    try:
        line = sys.stdin.buffer.readline(MAX_WORKER_REQUEST + 1)
        if not line.endswith(b"\n") or len(line) > MAX_WORKER_REQUEST:
            raise ValueError("Invalid worker request")
        config = read_object(line)
        token, model = config.get("token"), config.get("model", "")
        desktop = config.get("desktop", False)
        effort = config.get("effort", "")
        if not isinstance(desktop, bool):
            raise ValueError("Invalid desktop mode")
        if not desktop and len(line) > MAX_SESSION:
            raise ValueError("Invalid worker request")
        if not isinstance(token, str) or (desktop and len(token) > 512) or not PAT.fullmatch(token):
            raise GatewayError("Enter a GitHub fine-grained PAT with Copilot Requests permission.")
        if not isinstance(model, str) or (model and not MODEL_ID.fullmatch(model)):
            raise GatewayError("Enter a valid Copilot Claude model ID.")
        if effort not in ("", *EFFORT_LEVELS):
            raise GatewayError("Choose a valid reasoning effort level.")

        interaction_id = str(uuid.uuid4())
        if desktop:
            models = parse_worker_models(config.get("models"))
            if model and model not in models:
                raise GatewayError("The selected model is unavailable. Initialize again and select a model.")
            model = model or select_model(models)
            entry = models[model]
            if effort and effort not in entry.effort_levels:
                raise GatewayError(
                    f"{model} does not support {effort} reasoning effort. Choose a supported level or Auto."
                )
        else:
            models = {model: model} if model else load_models(token, interaction_id)
            model = model or select_model(models)
        with Gateway(
            token, interaction_id, models, desktop=desktop, default_model=model if desktop else "",
            effort=effort,
        ) as server:
            if desktop:
                model = server.default_alias
            base_url = "http://" + server.authority
            write_session_settings(directory, gateway_environment(base_url, server.key, model))
            send_state("ready", base_url=base_url, model=model, effort=server.effort)

            def stop_with_parent():
                # The GUI holds the input pipe open for the lifetime of this gateway.
                try:
                    sys.stdin.buffer.read(1)
                finally:
                    server.shutdown()

            threading.Thread(target=stop_with_parent, daemon=True).start()
            server.serve_forever()
        return 0
    except GatewayError as error:
        send_state("error", message=str(error))
    except TransportFailure as error:
        send_state("error", message=str(error))
    except (ValueError, RecursionError):
        send_state("error", message="Could not read the gateway configuration.")
    except BrokenPipeError:
        return 1
    except IO_ERRORS:
        send_state("error", message="Could not start the local gateway. Check the network or local permissions.")
    return 1


def connect_session(settings, claude):
    try:
        descriptor = os.open(settings, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("The settings file must be private")
            raw = file.read(MAX_SESSION + 1)
        if len(raw) > MAX_SESSION:
            raise ValueError("Invalid settings length")
        config = read_object(raw)
        env = config.get("env")
        if not isinstance(env, dict):
            raise ValueError("Missing session environment")
        base_url, key, model = (env.get(name) for name in (
            "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_MODEL",
        ))
        if not all(isinstance(value, str) for value in (base_url, key, model)):
            raise ValueError("Missing session credentials")
        address = SESSION_ADDRESS.fullmatch(base_url)
        if (not address or int(address[1]) > 65535 or not SESSION_KEY.fullmatch(key)
                or not MODEL_ID.fullmatch(model)
                or config != {"env": gateway_environment(base_url, key, model)}):
            raise ValueError("Invalid session credentials")

        # Confirm this specific local gateway still accepts its credential before launching Claude.
        connection = http.client.HTTPConnection(HOST, int(address[1]), timeout=2)
        try:
            connection.request("GET", "/v1/models", headers={"Authorization": "Bearer " + key})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ValueError("Gateway session could not be authenticated")
                models = read_object(response.read(MAX_CATALOG)).get("data")
                if not isinstance(models, list) or not any(
                    isinstance(item, dict) and item.get("id") == model for item in models
                ):
                    raise ValueError("Gateway session no longer has its configured model")
        finally:
            connection.close()
    except (ValueError, RecursionError, *IO_ERRORS) as error:
        raise GatewayError("The local gateway session has expired. Restart it in Claude Copilot.") from error
    return run_client(claude, settings, env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Exact Copilot model ID. This skips the model catalog request.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true",
        help="Send a short inference request using Copilot quota. Claude Code is not required.",
    )
    mode.add_argument("--gateway-worker", type=Path, help=argparse.SUPPRESS)
    mode.add_argument("--connect", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--claude", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.model and not MODEL_ID.fullmatch(args.model):
        parser.error("--model requires a Copilot Claude model ID, such as claude-sonnet-5")
    try:
        if args.gateway_worker is not None:
            return gateway_worker(args.gateway_worker)
        claude = shutil.which(args.claude or "claude")
        if not args.check and not claude:
            parser.exit(1, "Could not find claude. On macOS, run brew install --cask claude-code.\n")
        if args.connect is not None:
            return connect_session(args.connect, claude)
        token = read_token()
        interaction_id = str(uuid.uuid4())
        models = {args.model: args.model} if args.model else load_models(token, interaction_id)
        model = args.model or select_model(models)
        if args.check:
            check_inference(token, interaction_id, model)
            print(f"Copilot inference request succeeded ({model})")
            return 0
        return launch(claude, token, interaction_id, models, model)
    except (KeyboardInterrupt, EOFError):
        return 130
    except GatewayError as error:
        parser.exit(1, str(error) + "\n")
    except TransportFailure as error:
        parser.exit(1, str(error) + "\n")
    except IO_ERRORS:
        parser.exit(1, "Startup failed. Check that you can reach api.githubcopilot.com and run Claude Code.\n")


if __name__ == "__main__":
    sys.exit(main())
