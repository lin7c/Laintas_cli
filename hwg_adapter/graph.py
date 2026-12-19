"""Bounded graph scheduler for registered Python loops."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED, CancelledError
from math import isfinite
from threading import Event

from .adapter import as_graph, fanout_joins, parse, validate
from .runtime import (_resolve_ref, _edge_matches, _declared_node_outputs,
                      choose_edge, literal_value, run_hwo)


def _check(label, params, values):
    if not isinstance(values, dict):
        raise ValueError(f"Invalid output: {label}")
    for p in params:
        key = p["name"]
        value = values.get(key)
        if value is None:
            if not p["optional"]:
                raise ValueError(f"{label}: missing {key}")
            continue
        kind = p["type"]
        if kind and kind.startswith("enum(") and kind.endswith(")"):
            valid = str(value) in [part.strip() for part in kind[5:-1].split(",")]
        elif kind == "object":
            valid = isinstance(value, dict)
        elif kind == "array":
            valid = isinstance(value, list)
        elif kind == "int":
            valid = type(value) is int and abs(value) < 2**53
        elif kind in ("string", "file"):
            valid = isinstance(value, str)
        elif kind in ("bool", "boolean"):
            valid = isinstance(value, bool)
        elif kind in ("float", "number"):
            valid = type(value) in (int, float) and isfinite(value)
        else:
            valid = True
        if not valid:
            raise ValueError(f"{label}: invalid {key} ({kind})")


class Graph:
    def __init__(self, source, bindings):
        ast = parse(source)
        errors = validate(ast)
        graph = as_graph(ast)
        self.source = source
        self.io = next((s["io"] for s in ast if s["type"] == "graph"), {})
        self.nodes = {n["id"]: n for n in graph["nodes"]}
        self.edges = graph["edges"]
        self.registry = {loop.name: loop for loop in bindings}
        starts = set(self.nodes) - {e["to"] for e in self.edges}
        if len(starts) != 1:
            errors.append("Expected one start node")
        if len(self.registry) != len(bindings):
            errors.append("Duplicate HWO binding")
        if graph["schedule"]:
            errors.append("Schedules require a host scheduler")
        for node in self.nodes.values():
            if not node["manual"] and node["file"] not in self.registry:
                errors.append("Unbound HWO " + node["file"])
            if {"tools", "timeout", "cache"} & node.get("policy", {}).keys():
                errors.append("Host policy required for " + node["id"])
        if errors:
            raise ValueError("\n".join(errors))
        self.start = starts.pop()
        self.convergence = fanout_joins(graph["nodes"], self.edges)

    def run(self, inputs=None, **options):
        data = dict(inputs or {})
        for p in self.io.get("in", []):
            if p["default"] is not None:
                data.setdefault(p["name"], literal_value(p["default"]))
        _check("graph input", self.io.get("in", []), data)
        return self._drive(dict(source=self.source, input=data, ready=[self.start], steps=0,
                                visits={}, outputs={}, joins={}, loops={}), None, **options)

    def resume(self, checkpoint, node, values, **options):
        if (checkpoint["source"] != self.source or checkpoint["ready"][:1] != [node]
                or not self.nodes.get(node, {}).get("manual") or not isinstance(values, dict)):
            raise ValueError("Mismatched checkpoint or event")
        state = {k: v.copy() if isinstance(v, (list, dict)) else v for k, v in checkpoint.items()}
        return self._drive(state, values, **options)

    def _drive(self, state, event, *, signal=None, emit=None, max_steps=200, exists=None, services=None, capture=False):
        ready, inputs, outputs = state["ready"], state["input"], state["outputs"]
        visits, joins = state["visits"], state["joins"]
        pending = {}
        stop = Event()
        last = {}
        name = ""

        def notify(kind, name, data=None):
            if emit:
                emit(dict(type=kind, node=name, data=data))

        def execute(node, args, supplied):
            name = node["id"]
            iteration = visits.get(name, 0) + 1
            io = node.get("io", {})
            _check(name, io.get("in", []), args)
            retries = node.get("policy", {}).get("retry", 0)
            for attempt in range(1, 2 + retries):
                if stop.is_set():
                    raise CancelledError()
                detail = dict(iteration=iteration, attempt=attempt)
                if capture:
                    detail["input"] = args
                notify("started", name, detail)
                try:
                    raw = supplied if supplied is not None else run_hwo(
                        self.registry[node["file"]], args, node=name, iteration=iteration,
                        attempt=attempt, signal=stop, services=services, emit=lambda data: notify("progress", name, data))
                    _check(name, io.get("out", []), raw)
                    return _declared_node_outputs(node, raw)
                except Exception as exc:
                    if node["manual"] or stop.is_set() or attempt > retries:
                        raise
                    notify("retry", name, str(exc) if capture else None)

        def route(name, values):
            edges = [e for e in self.edges if e["from"] == name]
            if not edges:
                return
            ctx = dict(inputs=inputs, nodeOutputs=outputs, exists=exists)
            verdict = str(values.get("verdict", "PASS")).upper()
            matches = [e for e in edges if _edge_matches(e, verdict, values, ctx)]
            if not matches:
                raise ValueError("No matching edge: " + name)
            if edges[0].get("fanout"):
                joins[self.convergence[name]] = len(matches)
            else:
                edge = choose_edge(matches, state["loops"])
                if not edge:
                    raise ValueError("Exhausted maxLoops: " + name)
                matches = [edge]
            for edge in matches:
                dest = edge["to"]
                if dest in joins:
                    joins[dest] -= 1
                    if joins[dest]:
                        continue
                    del joins[dest]
                ready.append(dest)

        with ThreadPoolExecutor(max_workers=6) as pool:
            try:
                while ready or pending:
                    if signal and signal.is_set():
                        raise CancelledError()
                    while ready and len(pending) < 6:
                        name = ready[0]
                        node = self.nodes[name]
                        if node["manual"] and event is None:
                            if pending:
                                break
                            notify("waiting", name)
                            return dict(status="waiting", node=name, checkpoint=state)
                        state["steps"] += 1
                        if state["steps"] > max_steps:
                            raise ValueError("Graph step limit")
                        ready.pop(0)
                        if name in pending.values():
                            raise ValueError("Concurrent reentry: " + name)
                        args = {}
                        for p in node.get("io", {}).get("in", []):
                            ref = p["source"] or p["default"]
                            args[p["name"]] = _resolve_ref(
                                ref, inputs, outputs, loop={"count": visits.get(name, 0) + 1}
                            ) if ref else None
                            if ref and ref.startswith("[") and None in args[p["name"]]:
                                raise ValueError("Unresolved inputs: " + p["name"])
                        pending[pool.submit(execute, node, args, event)] = name
                        event = None
                    done, _ = wait(pending, timeout=0.05 if signal else None, return_when=FIRST_COMPLETED)
                    for future in done:
                        name = pending.pop(future)
                        last = future.result()
                        if signal and signal.is_set():
                            raise CancelledError()
                        visits[name] = visits.get(name, 0) + 1
                        outputs[name] = last
                        notify("completed", name, last if capture else None)
                        route(name, last)
                if joins:
                    raise ValueError("Incomplete join")
                out = self.io.get("out", [])
                result = {p["name"]: _resolve_ref(p["source"], inputs, outputs)
                          if p["source"] else last.get(p["name"]) for p in out} if out else last
                _check("graph output", out, result)
                return dict(status="completed", output=result)
            except BaseException as error:
                stop.set()
                notify("cancelled" if isinstance(error, CancelledError) else "failed", name)
                raise


def compile_hwg(source, bindings):
    return Graph(source, list(bindings))
