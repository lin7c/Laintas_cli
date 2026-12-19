"""Session-owned loopback services for /hwg and /hwo."""
import atexit
import os
from pathlib import Path
import secrets
import sys
from threading import Thread

import private_files
from .project import BUNDLE, load_project, save_bundle
from .server import LocalServer

_services = {}


def _stop(port):
    _, server, thread = _services.pop(port)
    server.shutdown()
    thread.join()
    server.server_close()


def close_all():
    for port in list(_services):
        _stop(port)


atexit.register(close_all)


def execute(kind, action, args):
    ports = [port for port, (owner, _, _) in _services.items() if owner == kind]
    if action == "list" and not args:
        return "\n".join(
            f"http://127.0.0.1:{port}  {server.runs.project.entry}  {server.runs.project.info['sha256'][:12]}"
            for port, (owner, server, _) in _services.items() if owner == kind
        ) or f"No running {kind.upper()} services."
    if action == "stop" and len(args) <= 1:
        if not args and len(ports) != 1:
            raise ValueError(f"Select a port with /{kind} list, then /{kind} stop <port>.")
        port = int(args[0]) if args else ports[0]
        if port not in ports:
            raise ValueError(f"No {kind.upper()} service on port {port} in this session.")
        _stop(port)
        return f"Stopped {kind.upper()} on port {port}."

    port = 0
    if action == "start" and len(args) >= 2 and args[-2] == "--port":
        port = int(args[-1])
        if not 0 <= port <= 65535:
            raise ValueError("Expected port in 0..65535.")
        args = args[:-2]
    if action not in ("start", "build") or len(args) > 1 or (args and args[0].startswith("--")):
        raise ValueError(f"Usage: /{kind} start [project] [--port N] | build [project] | list | stop [port]")
    path = Path(args[0] if args else ".").expanduser().absolute()
    private_files.check(path)
    project = load_project(path, kind=kind, read_text=private_files.read_text)
    if action == "build":
        out = (path if path.is_dir() else path.parent) / "build" / BUNDLE
        private_files.check(out, "write")
        private_files.check(out, "read")
        save_bundle(out, project.bundle)
        return f"Built {out}  {project.info['sha256'][:12]}"

    token = os.environ.get("WORKFLOW_SERVE_TOKEN")
    if not token and not sys.stderr.isatty():
        raise ValueError("Set WORKFLOW_SERVE_TOKEN for noninteractive startup.")
    server = LocalServer(project, port, token or secrets.token_urlsafe(32))
    port = server.server_port
    thread = Thread(target=server.serve_forever, args=(0.1,), name=f"{kind}:{port}", daemon=True)
    try:
        if not token:
            print("Session token", server.authorization.decode().split()[1], file=sys.stderr)
        thread.start()
    except BaseException:
        server.server_close()
        raise
    _services[port] = kind, server, thread
    missing = project.missing_settings()
    notice = f"\nMissing model settings: {', '.join(missing)}" if missing else ""
    return f"{project.entry}  http://127.0.0.1:{port}  /{kind} stop {port}{notice}"
