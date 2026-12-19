"""Shared HWG bindings and routing. Source: laintas-workflow/laintas_workflow/hwg."""
from __future__ import annotations

import re
from concurrent.futures import CancelledError
from dataclasses import dataclass
from threading import Event
from pathlib import Path
from typing import Callable, Optional

from .adapter import parse_condition, _split_top_level


def literal_value(raw: Optional[str], empty_as_none: bool = True):
    """Parse a workflow-DSL literal: quoted string, bool, or number.

    ``empty_as_none=True`` preserves the original hwo_runner semantics
    (empty/whitespace input parses to None); ``False`` preserves the
    original hwg_runner semantics (empty input parses to "").
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None if empty_as_none else s
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    if s == "true":
        return True
    if s == "false":
        return False
    try:
        if re.match(r"^-?\d+(?:\.\d+)?$", s):
            return float(s) if "." in s else int(s)
    except Exception:
        pass
    return s


def _literal_value(raw):
    return literal_value(raw, empty_as_none=False)


def _resolve_ref(ref: str, graph_inputs: dict, node_outputs: dict, node_output_history: Optional[dict] = None,
                 loop: Optional[dict] = None):
    if ref.startswith("[") and ref.endswith("]"):
        return [_resolve_ref(part, graph_inputs, node_outputs, node_output_history, loop)
                for part in _split_top_level(ref[1:-1])]
    if ref.startswith("$input."):
        return graph_inputs.get(ref[len("$input."):])
    if ref.startswith("$loop."):
        return (loop or {}).get(ref[len("$loop."):])
    m = re.match(r"^#([A-Za-z_][A-Za-z0-9_-]*)\.([A-Za-z_][A-Za-z0-9_-]*)(\[-1\])?#?$", ref)
    if m:
        node_id, field, previous = m.group(1), m.group(2), bool(m.group(3))
        if previous and node_output_history is not None:
            history = (node_output_history or {}).get(node_id) or []
            return (history[-1] if history else {}).get(field)
        return (node_outputs.get(node_id) or {}).get(field)
    return _literal_value(ref)


def _build_node_inputs(node: dict, graph_inputs: dict, node_outputs: dict, node_output_history: Optional[dict] = None) -> dict:
    # $loop.count is 1 on a node's first execution and increments every time the
    # graph routes back to it, so a looping node can tell attempt 1 from attempt 3
    # (history is appended after each run, so its length is the count so far).
    history = (node_output_history or {}).get(node.get("id")) or []
    loop = {"count": len(history) + 1}
    values = {}
    for p in (node.get("io") or {}).get("in", []):
        src = p.get("source") or p.get("default")
        values[p.get("name", "")] = _resolve_ref(src, graph_inputs, node_outputs, node_output_history, loop) if src else None
    return values


def _missing_graph_inputs(statements: list, inputs: dict) -> list:
    """Graph inputs declared in @graph in(...) but not supplied at launch.
    Without this they silently resolve to None inside every node."""
    graph = next((s for s in statements if s.get("type") == "graph"), None)
    if not graph:
        return []
    missing = []
    for p in ((graph.get("io") or {}).get("in") or []):
        name = p.get("name")
        if not name or p.get("optional") or p.get("default") is not None:
            continue
        if inputs.get(name) in (None, ""):
            missing.append(name)
    return missing


def _declared_node_outputs(node: dict, raw: dict) -> dict:
    specs = (node.get("io") or {}).get("out", [])
    if not specs:
        return raw
    return {p.get("name"): raw[p.get("name")] for p in specs if p.get("name") in raw}


def _coerce_compare(left, right):
    """Coerce two values for ordering comparison. Returns (a, b) as floats if
    both are numeric, as strings if both are non-numeric, or None if
    incomparable (e.g. None vs int)."""
    if left is None or right is None:
        return None
    try:
        return float(left), float(right)
    except (ValueError, TypeError):
        pass
    return str(left), str(right)


def _edge_matches(edge: dict, verdict: str, outputs: dict, ctx: Optional[dict] = None) -> bool:
    """Does this edge fire?

    Conditions the shared grammar understands (including and/or/not and
    exists(path)) are evaluated structurally; anything else falls through to
    _legacy_edge_matches, which is the original single-atom behaviour kept
    verbatim so no pre-existing graph changes meaning.
    """
    on = (edge.get("on") or "").strip()
    if not on:
        return True
    parsed = parse_condition(on)
    if parsed is not None:
        return _eval_condition(parsed, verdict, outputs, ctx or {})
    return _legacy_edge_matches(on, verdict, outputs)


def _eval_condition(node: dict, verdict: str, outputs: dict, ctx: dict) -> bool:
    kind = node.get("kind")
    if kind == "and":
        return all(_eval_condition(i, verdict, outputs, ctx) for i in node.get("items", []))
    if kind == "or":
        return any(_eval_condition(i, verdict, outputs, ctx) for i in node.get("items", []))
    if kind == "not":
        return not _eval_condition(node.get("item") or {}, verdict, outputs, ctx)
    if kind == "exists":
        return _path_exists(node.get("path", ""), ctx)
    if kind == "cmp":
        return _compare(outputs.get(node["field"]), node["op"], _literal_value(node["value"]))
    if kind == "in":
        left = str(outputs.get(node["field"], "")).upper()
        return left in [str(_literal_value(v)).upper() for v in node.get("values", [])]
    if kind == "verdict":
        return node.get("value", "").upper() == verdict
    return False


def _compare(left, op_str: str, right) -> bool:
    if op_str in ("==", "!="):
        equal = str(left).upper() == str(right).upper()
        return equal if op_str == "==" else not equal
    coerced = _coerce_compare(left, right)
    if coerced is None:
        return False
    a, b = coerced
    try:
        if op_str == ">":
            return a > b
        if op_str == "<":
            return a < b
        if op_str == ">=":
            return a >= b
        if op_str == "<=":
            return a <= b
    except TypeError:
        return False
    return False


_PATH_NODE_REF_RE = re.compile(r"#([A-Za-z_][A-Za-z0-9_-]*)\.([A-Za-z_][A-Za-z0-9_-]*)#")
_PATH_INPUT_REF_RE = re.compile(r"\$input\.([A-Za-z_][A-Za-z0-9_-]*)")


def _path_exists(raw: str, ctx: dict) -> bool:
    """exists(path) — the one condition the graph can check for itself.

    $input.x and #node.field# inside the path are substituted first; an
    unresolved reference makes the whole predicate False rather than testing a
    half-built path. Relative paths resolve against the run's working directory.
    """
    inputs = ctx.get("inputs") or {}
    outputs = ctx.get("nodeOutputs") or {}
    unresolved = []

    def sub_node(m):
        value = (outputs.get(m.group(1)) or {}).get(m.group(2))
        if value in (None, ""):
            unresolved.append(m.group(0))
            return ""
        return str(value)

    def sub_input(m):
        value = inputs.get(m.group(1))
        if value in (None, ""):
            unresolved.append(m.group(0))
            return ""
        return str(value)

    resolved = _PATH_INPUT_REF_RE.sub(sub_input, _PATH_NODE_REF_RE.sub(sub_node, raw)).strip()
    if unresolved or not resolved:
        return False
    if "exists" in ctx:
        return bool(ctx["exists"] and ctx["exists"](resolved))
    try:
        path = Path(resolved).expanduser()
        if not path.is_absolute():
            path = Path(ctx.get("cwd") or Path.cwd()) / path
        return path.exists()
    except (OSError, ValueError):
        return False


def _legacy_edge_matches(on: str, verdict: str, outputs: dict) -> bool:
    eq = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*(==|!=|>=|<=|>|<)\s*(.+)$", on)
    if eq:
        left = outputs.get(eq.group(1))
        right = _literal_value(eq.group(3))
        op_str = eq.group(2)
        if op_str in ("==", "!="):
            op = (lambda a, b: str(a).upper() == str(b).upper()) if op_str == "==" else (lambda a, b: str(a).upper() != str(b).upper())
            try:
                return bool(op(left, right))
            except Exception:
                return False
        coerced = _coerce_compare(left, right)
        if coerced is None:
            return False
        a, b = coerced
        try:
            if op_str == ">":
                return a > b
            if op_str == "<":
                return a < b
            if op_str == ">=":
                return a >= b
            if op_str == "<=":
                return a <= b
        except Exception:
            return False
    in_match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s+in\s+\[([^\]]*)\]$", on)
    if in_match:
        left = str(outputs.get(in_match.group(1), "")).upper()
        vals = [str(_literal_value(v)).upper() for v in in_match.group(2).split(",")]
        return left in vals
    return on.upper() == verdict



def choose_edge(edges, counts):
    for edge in edges:
        limit = edge.get("maxLoops")
        if limit is not None:
            key = f"{edge['from']}->{edge['to']}"
            count = counts.get(key, 0) + 1
            if count > limit:
                continue
            counts[key] = count
        return edge
    return None


@dataclass(frozen=True)
class LoopContext:
    input: dict
    node: str
    iteration: int
    attempt: int
    signal: Event
    emit: Callable
    services: dict


@dataclass(frozen=True)
class HWO:
    name: str
    run: Callable
    input_schema: Optional[Callable] = None
    output_schema: Optional[Callable] = None


def define_hwo(name, run, *, input_schema=None, output_schema=None):
    if not name or not callable(run):
        raise ValueError("Invalid HWO")
    return HWO(name, run, input_schema, output_schema)


def run_hwo(loop, inputs, *, node=None, iteration=1, attempt=1, signal=None, emit=None, services=None):
    signal = signal or Event()
    if signal.is_set():
        raise CancelledError()
    if loop.input_schema:
        inputs = loop.input_schema(inputs)
    ctx = LoopContext(inputs, node or loop.name, iteration, attempt, signal,
                      emit or (lambda _: None), services if services is not None else {})
    value = loop.run(ctx)
    if signal.is_set():
        raise CancelledError()
    return loop.output_schema(value) if loop.output_schema else value
