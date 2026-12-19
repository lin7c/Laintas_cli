"""The project graph page: a local web view of the registry.

A small HTTP server on 127.0.0.1 (the pattern the AI-PoW monitor uses):
a per-process random token guards every route, the page is one
self-contained HTML document, and JSON endpoints read and mutate the same
store the terminal commands use.

Rendering mirrors the main site's product graph: real DOM nodes on a
pannable/zoomable plane, SVG elbow wires with rounded corners drawn
between node positions. Dependencies sit at the bottom, dependents on
top; hovering a node dyes everything that depends on it -- the impact
view -- and leaves the rest dim.
"""
from __future__ import annotations

import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import store

_PREFERRED_PORT = 8770

_STATE = {"server": None, "token": "", "url": ""}


def build_state() -> dict:
    """Everything the page needs, in one payload."""
    registry = store.load_registry()
    visible = [p for p in registry["projects"] if p["status"] != "archived"]
    visible_ids = {p["id"] for p in visible}
    projects = []
    for project in visible:
        item = {key: project.get(key) for key in
                ("id", "name", "paths", "goal", "status", "next")}
        evidence = store.pow_evidence(project)
        if evidence:
            item["pow"] = evidence
        projects.append(item)
    edges = [{key: edge.get(key) for key in
              ("from", "to", "kind", "note", "cyclic")}
             for edge in registry["edges"]
             if edge["from"] in visible_ids and edge["to"] in visible_ids]
    return {"projects": projects, "edges": edges,
            "layout": store.load_layout(), "draft": store.load_draft()}


def _mutate(action: str, body: dict) -> dict:
    """Apply one page mutation through the store. Raises ValueError."""
    if action == "layout":
        store.set_position(str(body["id"]), float(body["x"]),
                           float(body["y"]))
        return {}
    if action == "layout/reset":
        store.clear_layout()
        return {}
    registry = store.load_registry()
    if action == "edges":
        edge, _created = store.add_edge(registry, str(body["from"]),
                                        str(body["to"]),
                                        str(body.get("note") or ""))
        store.save_registry(registry)
        return {"edge": edge}
    if action == "edges/delete":
        if not store.remove_edge(registry, str(body["from"]),
                                 str(body["to"])):
            raise ValueError("no such dependency")
        store.save_registry(registry)
        return {}
    if action == "edges/note":
        store.set_edge_note(registry, str(body["from"]), str(body["to"]),
                            str(body.get("note") or ""))
        store.save_registry(registry)
        return {}
    if action == "projects":
        import os
        path = str(body.get("path") or "").strip()
        if not path:
            raise ValueError("a path is required")
        if not os.path.isabs(path):
            path = os.path.join(os.getcwd(), path)
        project = store.add_project(registry, str(body.get("name") or ""),
                                    path)
        store.save_registry(registry)
        return {"project": project}
    if action == "projects/update":
        project = store.find_project(registry, str(body.get("id") or ""))
        if project is None:
            raise ValueError("no such project")
        for field in ("goal", "next", "status"):
            if field in body:
                store.set_field(registry, project["id"], field,
                                str(body[field]))
        store.save_registry(registry)
        return {"project": project}
    if action == "projects/remove":
        store.remove_project(registry, str(body.get("id") or ""))
        store.save_registry(registry)
        return {}
    if action == "draft/accept-project":
        if store.draft_accept_project(str(body.get("path") or "")) is None:
            raise ValueError("that draft project is gone")
        return {}
    if action == "draft/reject-project":
        if not store.draft_reject_project(str(body.get("path") or "")):
            raise ValueError("that draft project is gone")
        return {}
    if action == "draft/accept-edge":
        if store.draft_accept_edge(str(body.get("from_path") or ""),
                                   str(body.get("to_path") or "")) is None:
            raise ValueError("that draft edge is gone")
        return {}
    if action == "draft/reject-edge":
        if not store.draft_reject_edge(str(body.get("from_path") or ""),
                                       str(body.get("to_path") or "")):
            raise ValueError("that draft edge is gone")
        return {}
    if action == "draft/apply":
        return store.apply_draft()
    raise ValueError(f"unknown action: {action}")


def _make_handler(token: str):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):  # keep the terminal clean
            pass

        def _authorized(self, parsed) -> bool:
            given = self.headers.get("X-Project-Token") or ""
            if not given:
                given = (parse_qs(parsed.query).get("t") or [""])[0]
            return bool(given) and hmac.compare_digest(given, token)

        def _send(self, status, body, content_type, csp=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if csp:
                self.send_header("Content-Security-Policy", csp)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status, payload):
            self._send(status,
                       json.dumps(payload).encode("utf-8"),
                       "application/json; charset=utf-8",
                       csp="default-src 'none'")

        def do_GET(self):
            parsed = urlparse(self.path)
            if not self._authorized(parsed):
                self._json(401, {"ok": False, "error": "unauthorized"})
                return
            if parsed.path in ("/", "/index.html"):
                self._send(200, PAGE.encode("utf-8"),
                           "text/html; charset=utf-8",
                           csp="default-src 'self'; script-src 'unsafe-inline'; "
                               "style-src 'unsafe-inline'; connect-src 'self'; "
                               "img-src 'self' data:")
                return
            if parsed.path == "/api/state":
                self._json(200, {"ok": True, "state": build_state()})
                return
            self._json(404, {"ok": False, "error": "not_found"})

        def do_POST(self):
            parsed = urlparse(self.path)
            if not self._authorized(parsed):
                self._json(401, {"ok": False, "error": "unauthorized"})
                return
            if not parsed.path.startswith("/api/"):
                self._json(404, {"ok": False, "error": "not_found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(
                    self.rfile.read(length).decode("utf-8") or "{}")
                result = _mutate(parsed.path[len("/api/"):], body)
            except (ValueError, KeyError, TypeError) as exc:
                self._json(400, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:  # a broken store must not kill the page
                self._json(500, {"ok": False,
                                 "error": f"{type(exc).__name__}: {exc}"})
                return
            self._json(200, {"ok": True, "result": result})

    return Handler


def ensure_server() -> str:
    """Start the graph server if needed; return its URL (with token)."""
    if _STATE["server"] is not None:
        return _STATE["url"]
    token = secrets.token_urlsafe(24)
    handler = _make_handler(token)
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", _PREFERRED_PORT), handler)
    except OSError:
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True,
                              name="project-graph")
    thread.start()
    _STATE.update(server=httpd, token=token,
                  url=f"http://127.0.0.1:{port}/?t={token}")
    return _STATE["url"]


def stop_server() -> None:
    httpd = _STATE["server"]
    if httpd is not None:
        httpd.shutdown()
        httpd.server_close()
    _STATE.update(server=None, token="", url="")


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Projects</title>
<style>
:root{
  --bg:#0d1117; --surface:#161b22; --surface2:#21262d; --ink:#e6edf3;
  --muted:#a3adb8; --subtle:#8e98a4; --line:#30363d; --accent:#3fb950;
  --accent-bright:#4ade80; --warn:#e3b341; --error:#ff7b72; --link:#58a6ff;
  --sans:-apple-system,'Segoe UI',Helvetica,Arial,sans-serif;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  --ease:cubic-bezier(0.16,1,0.3,1);
}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 var(--sans);
  -webkit-font-smoothing:antialiased;overflow:hidden}
header{display:flex;align-items:center;gap:10px;padding:10px 14px;
  background:var(--surface);border-bottom:1px solid var(--line);flex-wrap:wrap}
header .title{font-weight:700;font-size:15px;margin-right:4px}
header input[type=search],header input[type=text]{background:var(--bg);
  border:1px solid var(--line);color:var(--ink);border-radius:6px;
  padding:5px 9px;font:13px var(--sans)}
header input:focus{outline:1px solid var(--accent);border-color:var(--accent)}
button{background:var(--surface2);color:var(--ink);border:1px solid var(--line);
  border-radius:6px;padding:5px 11px;font:13px var(--sans);cursor:pointer;
  transition:border-color .18s var(--ease),color .18s var(--ease)}
button:hover{border-color:var(--accent);color:var(--accent-bright)}
button.danger:hover{border-color:var(--error);color:var(--error)}
.spacer{flex:1}
#draftBtn .count{background:var(--warn);color:#0d1117;border-radius:8px;
  padding:0 6px;font-weight:700;margin-left:5px}
#stage{position:relative;height:calc(100vh - 53px);overflow:hidden;
  background:radial-gradient(circle,#1b2230 1px,transparent 1px) 0 0/28px 28px}
#world{position:absolute;left:0;top:0;width:100%;height:100%;
  transform-origin:0 0}
#wires{position:absolute;left:0;top:0;overflow:visible;pointer-events:none}
#wires path.wire{fill:none;stroke:#586069;stroke-width:1.6;
  transition:opacity .18s var(--ease),stroke .18s var(--ease)}
#wires path.hit{fill:none;stroke:transparent;stroke-width:12;pointer-events:stroke;cursor:pointer}
#wires path.wire.cyclic{stroke-dasharray:5 4}
#wires path.wire.hot{stroke:var(--accent)}
#wires path.wire.strong{stroke:var(--ink)}
#wires path.wire.dim{opacity:.12}
#wires path.wire.warn{stroke:var(--warn)}
#nodes{position:absolute;left:0;top:0}
.node{position:absolute;width:208px;padding:8px 11px 9px;cursor:grab;
  user-select:none;transition:opacity .18s var(--ease)}
.node:active{cursor:grabbing}
.node .nm{font-weight:700;font-size:14.5px;display:flex;align-items:center;gap:7px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.node .dot{width:9px;height:9px;border-radius:50%;flex:none}
.node .dot.active{background:var(--accent)}
.node .dot.paused{background:var(--warn)}
.node .dot.done{background:var(--subtle)}
.node .next{color:var(--muted);font-size:12px;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis;margin-top:1px}
.node .pow{color:var(--subtle);font:11px var(--mono);margin-top:1px}
.node.dim{opacity:.18}
.node.hot .nm{color:var(--accent-bright)}
.node.strong .nm{color:#fff}
.node.sel .nm{color:var(--accent-bright)}
.node.dropok .nm{color:var(--warn)}
.node .port{position:absolute;left:50%;bottom:-5px;width:11px;height:11px;
  margin-left:-5.5px;border-radius:50%;background:var(--surface2);
  border:2px solid #586069;cursor:crosshair}
.node .port:hover{border-color:var(--accent);background:var(--accent)}
aside{position:absolute;top:0;right:0;width:320px;max-width:88vw;height:100%;
  background:var(--surface);border-left:1px solid var(--line);padding:16px;
  overflow-y:auto;z-index:5}
aside h2{margin:0 0 4px;font-size:16px}
aside h3{margin:16px 0 6px;font-size:12px;text-transform:uppercase;
  letter-spacing:.06em;color:var(--subtle)}
aside label{display:block;font-size:12px;color:var(--muted);margin:10px 0 3px}
aside input[type=text],aside select,aside textarea{width:100%;
  background:var(--bg);border:1px solid var(--line);color:var(--ink);
  border-radius:6px;padding:6px 8px;font:13px var(--sans)}
aside textarea{resize:vertical;min-height:44px}
aside .row{display:flex;gap:8px;margin-top:14px;flex-wrap:wrap}
aside .meta{font:11.5px var(--mono);color:var(--subtle);word-break:break-all}
aside ul{margin:4px 0;padding-left:16px}
aside li{margin:2px 0}
aside li a{color:var(--link);cursor:pointer;text-decoration:none}
aside li a:hover{text-decoration:underline}
#edgePop{position:absolute;z-index:6;width:250px;background:var(--surface);
  border:1px solid var(--line);border-radius:8px;padding:11px;
  box-shadow:0 8px 28px rgba(0,0,0,.5)}
#edgePop .t{font-size:12.5px;color:var(--muted);margin-bottom:7px}
#edgePop textarea{width:100%;background:var(--bg);border:1px solid var(--line);
  color:var(--ink);border-radius:6px;padding:6px 8px;font:13px var(--sans);
  min-height:40px;resize:vertical}
#edgePop .row{display:flex;gap:7px;margin-top:9px}
#draftPanel{left:0;right:auto;border-left:none;border-right:1px solid var(--line)}
.ditem{border:1px solid var(--line);border-radius:8px;padding:9px 11px;margin:9px 0}
.ditem .dn{font-weight:600}
.ditem .dp{font:11px var(--mono);color:var(--subtle);word-break:break-all}
.ditem .ev{font-size:12px;color:var(--muted);margin-top:3px}
.ditem .row{display:flex;gap:7px;margin-top:8px}
.tag{font-size:11px;color:var(--warn);border:1px solid var(--warn);
  border-radius:8px;padding:0 6px;margin-left:6px}
.empty{position:absolute;left:50%;top:42%;transform:translate(-50%,-50%);
  color:var(--subtle);text-align:center;font-size:14.5px;max-width:420px}
</style>
</head>
<body>
<header>
  <span class="title">Projects</span>
  <input id="search" type="search" placeholder="Search projects" size="18">
  <span class="spacer"></span>
  <input id="addName" type="text" placeholder="New project name" size="16">
  <input id="addPath" type="text" placeholder="Path" size="22">
  <button id="addBtn" type="button">Add project</button>
  <button id="layoutBtn" type="button">Auto-layout</button>
  <button id="draftBtn" type="button" hidden>Scan draft<span class="count" id="draftCount"></span></button>
</header>
<div id="stage">
  <div id="world">
    <svg id="wires" width="10" height="10" aria-hidden="true">
      <defs>
        <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5"
          markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#586069"></path>
        </marker>
      </defs>
    </svg>
    <div id="nodes"></div>
  </div>
  <div id="empty" class="empty" hidden>No projects yet.<br>
    Add one above, or run <b>/project scan</b> in the terminal to draft a map from a directory.</div>
  <aside id="panel" hidden></aside>
  <aside id="draftPanel" hidden></aside>
  <div id="edgePop" hidden></div>
</div>
<script>
"use strict";
const TOKEN = new URLSearchParams(location.search).get("t") || "";
const NODE_W = 208, ROW_H = 168, COL_W = 264;
let S = null;              // server state
let view = {x: 30, y: 30, k: 1};
let pos = {};              // id -> {x, y}
let size = {};             // id -> {w, h}
let selected = null;       // selected project id
let hoverId = null;
let drag = null;           // active pointer gesture
let suppressClick = false;

const stage = document.getElementById("stage");
const world = document.getElementById("world");
const wires = document.getElementById("wires");
const nodesEl = document.getElementById("nodes");
const panel = document.getElementById("panel");
const draftPanel = document.getElementById("draftPanel");
const edgePop = document.getElementById("edgePop");

function esc(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, c =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
}
async function api(path, body) {
  const res = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: {"X-Project-Token": TOKEN, "Content-Type": "application/json"},
    body: body ? JSON.stringify(body) : undefined});
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.ok === false) throw new Error(data.error || res.statusText);
  return data;
}
function projectById(id) { return S.projects.find(p => p.id === id); }
function depsOf(id) { return S.edges.filter(e => e.from === id).map(e => e.to); }
function dependentsOf(id) {
  return S.edges.filter(e => e.to === id).map(e => e.from);
}
function reachableFrom(start, follow) {
  const seen = new Set(), stack = [start];
  while (stack.length) {
    const node = stack.pop();
    if (seen.has(node)) continue;
    seen.add(node);
    for (const next of follow(node)) stack.push(next);
  }
  return seen;
}

/* ── layout ─────────────────────────────────────────────────────────── */
function autoLayout() {
  const layer = {};
  function depth(id, stack) {
    if (layer[id] !== undefined) return layer[id];
    if (stack.has(id)) return 0;
    stack.add(id);
    let best = 0;
    for (const target of depsOf(id)) best = Math.max(best, depth(target, stack) + 1);
    stack.delete(id);
    layer[id] = best;
    return best;
  }
  for (const p of S.projects) depth(p.id, new Set());
  const maxLayer = Math.max(0, ...Object.values(layer));
  const byLayer = new Map();
  for (const p of S.projects) {
    const key = layer[p.id];
    if (!byLayer.has(key)) byLayer.set(key, []);
    byLayer.get(key).push(p);
  }
  const widest = Math.max(1, ...[...byLayer.values()].map(list => list.length));
  const out = {};
  for (const [lvl, list] of byLayer) {
    list.sort((a, b) => a.name.localeCompare(b.name));
    const offset = (widest - list.length) * COL_W / 2;
    list.forEach((p, i) => {
      out[p.id] = {x: 30 + offset + i * COL_W, y: 30 + (maxLayer - lvl) * ROW_H};
    });
  }
  return out;
}
function computePositions() {
  const auto = autoLayout();
  pos = {};
  for (const p of S.projects) {
    const saved = S.layout[p.id];
    pos[p.id] = saved ? {x: saved.x, y: saved.y} : auto[p.id];
  }
}

/* ── rendering ──────────────────────────────────────────────────────── */
function applyView() {
  world.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.k})`;
}
function elbow(x1, y1, x2, y2) {
  const my = (y1 + y2) / 2;
  const r = Math.min(10, Math.abs(y2 - y1) / 2);
  if (Math.abs(x1 - x2) < 1 || Math.abs(y2 - y1) < 4) {
    return `M ${x1} ${y1} L ${x2} ${y2}`;
  }
  const s = Math.sign(y2 - y1), t = Math.sign(x2 - x1);
  return `M ${x1} ${y1} L ${x1} ${my - s * r} Q ${x1} ${my} ${x1 + t * r} ${my} ` +
         `L ${x2 - t * r} ${my} Q ${x2} ${my} ${x2} ${my + s * r} L ${x2} ${y2}`;
}
function impactSets() {
  if (!hoverId) return null;
  const downstream = reachableFrom(hoverId, id => dependentsOf(id));
  const direct = new Set(depsOf(hoverId));
  return {downstream, direct};
}
function drawWires(temp) {
  const sets = impactSets();
  let html = wires.querySelector("defs").outerHTML;
  for (const e of S.edges) {
    const a = pos[e.from], b = pos[e.to];
    if (!a || !b) continue;
    const sa = size[e.from] || {w: NODE_W, h: 58};
    const sb = size[e.to] || {w: NODE_W, h: 58};
    const d = elbow(a.x + sa.w / 2, a.y + sa.h, b.x + sb.w / 2, b.y);
    let cls = "wire" + (e.cyclic ? " cyclic" : "");
    if (sets) {
      const hot = sets.downstream.has(e.from) && sets.downstream.has(e.to);
      const strong = e.from === hoverId;
      cls += hot ? " hot" : strong ? " strong" : " dim";
    }
    const title = e.note ? `<title>${esc(e.note)}</title>` : "";
    html += `<path class="${cls}" d="${d}" marker-end="url(#arrow)">${title}</path>` +
            `<path class="hit" d="${d}" data-from="${esc(e.from)}" data-to="${esc(e.to)}"></path>`;
  }
  if (temp) {
    html += `<path class="wire${temp.warn ? " warn" : ""}" d="${temp.d}"></path>`;
  }
  wires.innerHTML = html;
}
function render() {
  document.getElementById("empty").hidden = S.projects.length > 0;
  const sets = impactSets();
  nodesEl.innerHTML = "";
  for (const p of S.projects) {
    const el = document.createElement("div");
    el.className = "node";
    el.dataset.id = p.id;
    el.style.left = pos[p.id].x + "px";
    el.style.top = pos[p.id].y + "px";
    let cls = "";
    if (sets) {
      cls = sets.downstream.has(p.id) && p.id !== hoverId ? " hot"
        : sets.direct.has(p.id) ? " strong" : " dim";
    }
    if (selected === p.id) cls += " sel";
    el.className += cls;
    const pow = p.pow ? `<div class="pow">AI-PoW ${esc(p.pow.score)}` +
      (p.pow.grade ? ` (${esc(p.pow.grade)})` : "") +
      (p.pow.commit ? ` · ${esc(p.pow.commit)}` : "") + `</div>` : "";
    el.innerHTML =
      `<div class="nm"><span class="dot ${esc(p.status)}"></span>${esc(p.name)}</div>` +
      (p.next ? `<div class="next">${esc(p.next)}</div>` : "") + pow +
      `<div class="port" title="Drag to a project this one depends on"></div>`;
    nodesEl.appendChild(el);
    size[p.id] = {w: el.offsetWidth, h: el.offsetHeight};
  }
  drawWires();
  renderDraftButton();
}
function renderDraftButton() {
  const btn = document.getElementById("draftBtn");
  const draft = S.draft;
  const count = draft ? (draft.projects || []).length + (draft.edges || []).length : 0;
  btn.hidden = count === 0;
  document.getElementById("draftCount").textContent = count || "";
}

/* ── selection panel ────────────────────────────────────────────────── */
function centerOn(id) {
  const p = pos[id];
  if (!p) return;
  const rect = stage.getBoundingClientRect();
  const w = (size[id] || {w: NODE_W}).w;
  view.x = rect.width / 2 - (p.x + w / 2) * view.k;
  view.y = rect.height / 3 - p.y * view.k;
  applyView();
}
function openPanel(id) {
  selected = id;
  const p = projectById(id);
  if (!p) { panel.hidden = true; return; }
  const names = list => list.length
    ? `<ul>${list.map(q => `<li><a data-jump="${esc(q.id)}">${esc(q.name)}</a></li>`).join("")}</ul>`
    : `<div class="meta">none</div>`;
  const pow = p.pow ? `<h3>AI-PoW</h3><div class="meta">latest proof ` +
    `${esc(p.pow.score)}${p.pow.grade ? ` (${esc(p.pow.grade)})` : ""}` +
    `${p.pow.commit ? ` for ${esc(p.pow.commit)}` : ""}</div>` : "";
  panel.innerHTML =
    `<h2>${esc(p.name)}</h2>` +
    `<div class="meta">${p.paths.map(esc).join("<br>")}</div>` +
    `<label>Status</label><select id="fStatus">` +
    ["active", "paused", "done", "archived"].map(s =>
      `<option value="${s}"${s === p.status ? " selected" : ""}>${s}</option>`).join("") +
    `</select>` +
    `<label>Goal</label><textarea id="fGoal">${esc(p.goal)}</textarea>` +
    `<label>Next step</label><textarea id="fNext">${esc(p.next)}</textarea>` +
    `<div class="row"><button id="fSave" type="button">Save</button>` +
    `<button id="fRemove" type="button" class="danger">Remove project</button></div>` +
    `<h3>Depends on</h3>${names(depsOf(id).map(projectById).filter(Boolean))}` +
    `<h3>Depended on by</h3>${names(dependentsOf(id).map(projectById).filter(Boolean))}` +
    pow;
  panel.hidden = false;
  panel.querySelectorAll("[data-jump]").forEach(a =>
    a.addEventListener("click", () => { centerOn(a.dataset.jump); openPanel(a.dataset.jump); render(); }));
  document.getElementById("fSave").addEventListener("click", async () => {
    try {
      await api("/api/projects/update", {id,
        status: document.getElementById("fStatus").value,
        goal: document.getElementById("fGoal").value,
        next: document.getElementById("fNext").value});
      await load();
    } catch (err) { alert(err.message); }
  });
  document.getElementById("fRemove").addEventListener("click", async () => {
    if (!confirm(`Remove ${p.name} and its dependencies?`)) return;
    try {
      await api("/api/projects/remove", {id});
      selected = null; panel.hidden = true;
      await load();
    } catch (err) { alert(err.message); }
  });
  render();
}

/* ── edge popover ───────────────────────────────────────────────────── */
function openEdgePop(from, to, clientX, clientY) {
  const edge = S.edges.find(e => e.from === from && e.to === to);
  if (!edge) return;
  const a = projectById(from), b = projectById(to);
  const rect = stage.getBoundingClientRect();
  edgePop.innerHTML =
    `<div class="t">${esc(a.name)} depends on ${esc(b.name)}` +
    (edge.cyclic ? ` <span class="tag">cycle</span>` : "") + `</div>` +
    `<textarea id="eNote" placeholder="Note">${esc(edge.note || "")}</textarea>` +
    `<div class="row"><button id="eSave" type="button">Save note</button>` +
    `<button id="eDel" type="button" class="danger">Delete</button>` +
    `<button id="eClose" type="button">Close</button></div>`;
  edgePop.style.left = Math.min(clientX - rect.left, rect.width - 262) + "px";
  edgePop.style.top = Math.min(clientY - rect.top, rect.height - 170) + "px";
  edgePop.hidden = false;
  document.getElementById("eSave").addEventListener("click", async () => {
    try {
      await api("/api/edges/note", {from, to,
        note: document.getElementById("eNote").value});
      edgePop.hidden = true; await load();
    } catch (err) { alert(err.message); }
  });
  document.getElementById("eDel").addEventListener("click", async () => {
    try {
      await api("/api/edges/delete", {from, to});
      edgePop.hidden = true; await load();
    } catch (err) { alert(err.message); }
  });
  document.getElementById("eClose").addEventListener("click",
    () => { edgePop.hidden = true; });
}

/* ── draft panel ────────────────────────────────────────────────────── */
function renderDraft() {
  const draft = S.draft;
  if (!draft) { draftPanel.hidden = true; return; }
  let html = `<h2>Scan draft</h2><div class="meta">${esc(draft.root || "")}</div>`;
  for (const item of draft.projects || []) {
    html += `<div class="ditem"><span class="dn">${esc(item.name)}</span>` +
      (item.registered ? `<span class="tag">registered</span>` : "") +
      `<div class="dp">${esc(item.path)}</div>` +
      (item.description ? `<div class="ev">${esc(item.description)}</div>` : "") +
      `<div class="row">` +
      (item.registered ? "" : `<button data-accept-project="${esc(item.path)}" type="button">Accept</button>`) +
      `<button data-reject-project="${esc(item.path)}" type="button">Dismiss</button></div></div>`;
  }
  for (const edge of draft.edges || []) {
    html += `<div class="ditem"><span class="dn">${esc(edge.from_name)} depends on ${esc(edge.to_name)}</span>` +
      (edge.evidence || []).map(ev => `<div class="ev">${esc(ev)}</div>`).join("") +
      `<div class="row"><button data-accept-edge="${esc(edge.from_path)}|${esc(edge.to_path)}" type="button">Accept</button>` +
      `<button data-reject-edge="${esc(edge.from_path)}|${esc(edge.to_path)}" type="button">Reject</button></div></div>`;
  }
  html += `<div class="row"><button id="dApply" type="button">Apply all</button>` +
          `<button id="dClose" type="button">Close</button></div>`;
  draftPanel.innerHTML = html;
  draftPanel.hidden = false;
  const bind = (selector, fn) => draftPanel.querySelectorAll(selector)
    .forEach(el => el.addEventListener("click", () => fn(el)));
  bind("[data-accept-project]", async el => {
    try { await api("/api/draft/accept-project", {path: el.dataset.acceptProject}); await load(); renderDraft(); }
    catch (err) { alert(err.message); } });
  bind("[data-reject-project]", async el => {
    try { await api("/api/draft/reject-project", {path: el.dataset.rejectProject}); await load(); renderDraft(); }
    catch (err) { alert(err.message); } });
  bind("[data-accept-edge]", async el => {
    const [from_path, to_path] = el.dataset.acceptEdge.split("|");
    try { await api("/api/draft/accept-edge", {from_path, to_path}); await load(); renderDraft(); }
    catch (err) { alert(err.message); } });
  bind("[data-reject-edge]", async el => {
    const [from_path, to_path] = el.dataset.rejectEdge.split("|");
    try { await api("/api/draft/reject-edge", {from_path, to_path}); await load(); renderDraft(); }
    catch (err) { alert(err.message); } });
  document.getElementById("dApply").addEventListener("click", async () => {
    try { await api("/api/draft/apply", {}); draftPanel.hidden = true; await load(); }
    catch (err) { alert(err.message); } });
  document.getElementById("dClose").addEventListener("click",
    () => { draftPanel.hidden = true; });
}

/* ── pointer gestures ───────────────────────────────────────────────── */
function toWorld(clientX, clientY) {
  const rect = stage.getBoundingClientRect();
  return {x: (clientX - rect.left - view.x) / view.k,
          y: (clientY - rect.top - view.y) / view.k};
}
stage.addEventListener("pointerdown", event => {
  if (event.button !== 0) return;
  const port = event.target.closest(".port");
  const nodeEl = event.target.closest(".node");
  if (port && nodeEl) {
    const id = nodeEl.dataset.id;
    const start = pos[id], s = size[id] || {w: NODE_W, h: 58};
    drag = {kind: "link", from: id, x1: start.x + s.w / 2, y1: start.y + s.h,
            over: null, warn: false};
    event.preventDefault();
    return;
  }
  if (nodeEl) {
    const id = nodeEl.dataset.id;
    const w = toWorld(event.clientX, event.clientY);
    drag = {kind: "node", id, dx: w.x - pos[id].x, dy: w.y - pos[id].y,
            moved: false};
    return;
  }
  if (event.target.closest("#wires") || event.target === stage ||
      event.target === world || event.target === nodesEl) {
    drag = {kind: "pan", sx: event.clientX - view.x, sy: event.clientY - view.y};
  }
});
window.addEventListener("pointermove", event => {
  if (!drag) return;
  if (drag.kind === "pan") {
    view.x = event.clientX - drag.sx;
    view.y = event.clientY - drag.sy;
    applyView();
    return;
  }
  const w = toWorld(event.clientX, event.clientY);
  if (drag.kind === "node") {
    pos[drag.id] = {x: w.x - drag.dx, y: w.y - drag.dy};
    drag.moved = true;
    const el = nodesEl.querySelector(`[data-id="${CSS.escape(drag.id)}"]`);
    if (el) { el.style.left = pos[drag.id].x + "px"; el.style.top = pos[drag.id].y + "px"; }
    drawWires();
    return;
  }
  if (drag.kind === "link") {
    const under = document.elementFromPoint(event.clientX, event.clientY);
    const targetEl = under ? under.closest(".node") : null;
    const target = targetEl && targetEl.dataset.id !== drag.from
      ? targetEl.dataset.id : null;
    drag.over = target;
    drag.warn = target
      ? reachableFrom(target, id => depsOf(id)).has(drag.from) : false;
    nodesEl.querySelectorAll(".node").forEach(el =>
      el.classList.toggle("dropok", el.dataset.id === target));
    drawWires({d: elbow(drag.x1, drag.y1, w.x, w.y), warn: drag.warn});
  }
});
window.addEventListener("pointerup", async event => {
  if (!drag) return;
  const finished = drag;
  drag = null;
  nodesEl.querySelectorAll(".node").forEach(el => el.classList.remove("dropok"));
  if (finished.kind === "node") {
    if (finished.moved) {
      suppressClick = true;
      setTimeout(() => { suppressClick = false; }, 50);
      try {
        await api("/api/layout", {id: finished.id,
          x: Math.round(pos[finished.id].x), y: Math.round(pos[finished.id].y)});
        S.layout[finished.id] = pos[finished.id];
      } catch (err) { alert(err.message); }
    }
    return;
  }
  if (finished.kind === "link") {
    drawWires();
    const target = finished.over;
    if (target && target !== finished.from) {
      if (finished.warn && !confirm(
          "That dependency creates a cycle. Create it anyway?")) return;
      try {
        await api("/api/edges", {from: finished.from, to: target, note: ""});
        await load();
      } catch (err) { alert(err.message); }
    }
  }
});
stage.addEventListener("wheel", event => {
  event.preventDefault();
  const rect = stage.getBoundingClientRect();
  const cx = event.clientX - rect.left, cy = event.clientY - rect.top;
  const factor = Math.exp(-event.deltaY * 0.0012);
  const k = Math.min(2, Math.max(0.3, view.k * factor));
  view.x = cx - (cx - view.x) * (k / view.k);
  view.y = cy - (cy - view.y) * (k / view.k);
  view.k = k;
  applyView();
}, {passive: false});
stage.addEventListener("click", event => {
  if (suppressClick) return;
  const hit = event.target.closest("path.hit");
  if (hit) { openEdgePop(hit.dataset.from, hit.dataset.to, event.clientX, event.clientY); return; }
  const nodeEl = event.target.closest(".node");
  if (nodeEl) { openPanel(nodeEl.dataset.id); return; }
  if (!event.target.closest("aside") && !event.target.closest("#edgePop")) {
    panel.hidden = true; edgePop.hidden = true; selected = null; render();
  }
});
nodesEl.addEventListener("mouseover", event => {
  if (drag) return;
  const nodeEl = event.target.closest(".node");
  const id = nodeEl ? nodeEl.dataset.id : null;
  if (id !== hoverId) { hoverId = id; render(); }
});
nodesEl.addEventListener("mouseleave", () => {
  if (drag) return;
  hoverId = null; render();
});

/* ── top bar ────────────────────────────────────────────────────────── */
document.getElementById("search").addEventListener("input", event => {
  const query = event.target.value.trim().toLowerCase();
  nodesEl.querySelectorAll(".node").forEach(el => {
    const p = projectById(el.dataset.id);
    el.classList.toggle("dim",
      Boolean(query) && !(p && p.name.toLowerCase().includes(query)));
  });
});
document.getElementById("addBtn").addEventListener("click", async () => {
  const name = document.getElementById("addName").value.trim();
  const path = document.getElementById("addPath").value.trim();
  if (!name || !path) { alert("Give the project a name and a path."); return; }
  try {
    await api("/api/projects", {name, path});
    document.getElementById("addName").value = "";
    document.getElementById("addPath").value = "";
    await load();
  } catch (err) { alert(err.message); }
});
document.getElementById("layoutBtn").addEventListener("click", async () => {
  try {
    await api("/api/layout/reset", {});
    await load();
  } catch (err) { alert(err.message); }
});
document.getElementById("draftBtn").addEventListener("click", renderDraft);

/* ── boot ───────────────────────────────────────────────────────────── */
async function load() {
  const data = await api("/api/state");
  S = data.state;
  computePositions();
  applyView();
  render();
  if (!draftPanel.hidden) renderDraft();
  if (selected && projectById(selected)) openPanel(selected);
}
load().catch(err => {
  document.getElementById("empty").hidden = false;
  document.getElementById("empty").textContent = "Could not load the project state: " + err.message;
});
</script>
</body>
</html>
"""
