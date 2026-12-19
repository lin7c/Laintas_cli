"""Interactive workflow service lifecycle using real loopback sockets."""
import http.client
import json
import os
import re
import secrets
import time
from unittest.mock import patch

import pytest

import laintas_cli as cli
import private_files
from workflow_host import commands
from workflow_host.project import init_project, load_project


def slash(command):
    action, _, parts = cli._parse_slash_command(command)
    cli._validate_slash_args(action, parts[1:])
    with cli.console.capture() as output:
        {"/hwg": cli._cmd_hwg, "/hwo": cli._cmd_hwo}[action](parts, {})
    return output.get()


def test_build_and_privacy(tmp_path):
    folder = tmp_path / "my graph"
    init_project(folder)
    with patch.object(private_files, "read_text", side_effect=private_files.PrivateFileError("Denied")):
        assert "Denied" in slash(f'/hwg build "{folder}"')
    assert not (folder / "build").exists()
    assert "Built" in slash(f'/hwg build "{folder}"')
    bundle = folder / "build/workflow.bundle.json"
    assert load_project(bundle).run({"name": "Ada"})["output"] == {"message": "Hello, Ada!"}
    assert "Expected .hwo" in slash(f'/hwo start "{bundle}"')
    assert "Usage" in slash('/hwg start a b')
    assert "Expected port" in slash('/hwg start --port 65536')


@pytest.mark.skipif(os.getenv("TEST_WORKFLOW_HTTP") != "1", reason="requires loopback sockets")
def test_session_services(tmp_path, monkeypatch):
    token = secrets.token_hex()
    monkeypatch.setenv("WORKFLOW_SERVE_TOKEN", token)
    init_project(tmp_path)
    def request(port, path, data=None, auth=True):
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = "Bearer " + token
        try:
            client.request("POST" if data else "GET", path, json.dumps(data) if data else None, headers)
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    try:
        for kind, file in (("hwg", "main.hwg"), ("hwo", "hello.hwo")):
            out = slash(f'/{kind} start "{tmp_path / file}" --port 0')
            assert token not in out
            port = int(re.search(r"127\.0\.0\.1:(\d+)", out)[1])
            assert str(port) in slash(f'/{kind} list')
            assert request(port, "/v1/project", auth=False)[0] == 401
            status, run = request(port, "/v1/runs", {"inputs": {"name": "Ada"}})
            assert status == 202
            for _ in range(100):
                view = request(port, "/v1/runs/" + run["id"])[1]
                if view["status"] != "running":
                    break
                time.sleep(0.01)
            assert view["output"] == {"message": "Hello, Ada!"}
        assert "No HWG service" in slash(f'/hwg stop {port}')
        assert "Stopped" in slash('/hwg stop')
        assert request(port, "/health")[0] == 200
        assert "Stopped" in slash(f'/hwo stop {port}')
        with pytest.raises(OSError):
            request(port, "/health")
    finally:
        commands.close_all()
