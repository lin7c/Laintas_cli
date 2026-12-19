"""Single-project, loopback-only development server. No remote code loading."""
from concurrent.futures import ThreadPoolExecutor, CancelledError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
from threading import Event, RLock
from uuid import uuid4

from hwg_adapter.graph import _check


class Runs:
    def __init__(self, project):
        self.project = project
        self.lock = RLock()
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.runs = {}

    def view(self, run):
        return {k: v for k, v in run.items() if k not in ("signal", "checkpoint")}

    def start(self, inputs):
        if self.project.missing_settings():
            return 503, {"error": "Model configuration missing", "missing": self.project.missing_settings()}
        if not isinstance(inputs, dict):
            raise ValueError("Expected inputs object")
        _check("inputs", [p for p in self.project.io["in"] if p["default"] is None], inputs)
        with self.lock:
            if len(self.runs) >= 100:
                old = next((k for k, r in self.runs.items()
                            if r["status"] in ("completed", "failed", "cancelled")), None)
                if not old:
                    return 429, {"error": "Too many active runs"}
                del self.runs[old]
            run = dict(id=uuid4().hex, signal=Event(), status="running", revision=1,
                       sha256=self.project.info["sha256"], events=[])
            self.runs[run["id"]] = run
            self.pool.submit(self.execute, run, self.project.run, inputs)
            return 202, self.view(run)

    def execute(self, run, call, *args):
        def notify(event):
            with self.lock:
                run["events"] = [*run["events"][-199:], event]

        try:
            result = call(*args, signal=run["signal"], emit=notify)
        except CancelledError:
            result = dict(status="cancelled")
        except (ValueError, OSError) as exc:
            result = dict(status="failed", error=str(exc))
        except Exception:
            result = dict(status="failed", error="Workflow failed")
        with self.lock:
            run.update(dict(status="cancelled") if run["signal"].is_set() else result)

    def handle(self, run_id, action, body):
        with self.lock:
            run = self.runs.get(run_id)
            if not run:
                return 404, {"error": "Unknown run"}
            if action == "cancel" and run["status"] in ("running", "waiting"):
                run["signal"].set()
                run.pop("checkpoint", None)
                run.pop("node", None)
                run["status"] = "cancelled" if run["status"] == "waiting" else "cancelling"
            elif action == "resume" and run["status"] == "waiting":
                if (body.get("node") != run["node"] or body.get("revision") != run["revision"]):
                    return 409, {"error": "Stale or wrong event"}
                values = body.get("values")
                node = self.project.graph.nodes[run["node"]]
                _check("event", node.get("io", {}).get("out", []), values)
                run.update(status="running", revision=run["revision"] + 1)
                self.pool.submit(self.execute, run, self.project.resume,
                                 run.pop("checkpoint"), run.pop("node"), values)
            elif action:
                return 409, {"error": "Run is not available for this action"}
            return 200, self.view(run)

    def close(self):
        with self.lock:
            for run in self.runs.values():
                run["signal"].set()
        self.pool.shutdown(cancel_futures=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Do not log inputs, authorization or query strings.

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def route(self):
        if self.command == "GET" and self.path == "/health":
            return 200, {"ok": True}
        auth = self.headers.get("Authorization", "").encode()
        if not secrets.compare_digest(auth, self.server.authorization):
            return 401, {"error": "Bearer token required"}
        runs = self.server.runs
        if self.command == "GET" and self.path == "/v1/project":
            return 200, dict(runs.project.info, missing=runs.project.missing_settings())
        body = {}
        if self.command == "POST":
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 1024 * 1024:
                return 413, {"error": "Request exceeds 1 MiB"}
            if length:
                if self.headers.get_content_type() != "application/json":
                    return 415, {"error": "Expected application/json"}
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError("Expected JSON object")
            if self.path == "/v1/runs":
                return runs.start(body.get("inputs", {}))
        match = re.fullmatch(r"/v1/runs/([0-9a-f]{32})(?:/(resume|cancel))?", self.path)
        if match and bool(match[2]) == (self.command == "POST"):
            return runs.handle(match[1], match[2], body)
        return 404, {"error": "Unknown route"}

    def do_GET(self):
        try:
            status, body = self.route()
        except (ValueError, TypeError) as exc:
            status, body = 400, {"error": str(exc)}
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET


class LocalServer(ThreadingHTTPServer):
    def __init__(self, project, port, token):
        if not token or not token.isascii() or not token.isprintable():
            raise ValueError("Expected a printable token")
        self.authorization = ("Bearer " + token).encode()
        self.runs = Runs(project)
        super().__init__(("127.0.0.1", port), Handler)

    def server_close(self):
        super().server_close()
        self.runs.close()
