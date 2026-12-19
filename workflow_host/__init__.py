"""Embeddable workflow SDK. Hosts supply all executable bindings."""
from dataclasses import replace

from hwg_adapter import adapter as hwg
from hwo_adapter import adapter as hwo
from hwg_adapter.graph import compile_hwg, _check
from hwg_adapter.runtime import HWO, LoopContext, define_hwo, run_hwo, literal_value


def prompt_hwo(name, source, execute):
    ast = hwo.parse(source)
    errors = hwo.validate(ast)
    if errors:
        raise ValueError("\n".join(errors))
    io = next((item["io"] for item in ast if item["type"] == "workflow"), {})

    def run(ctx):
        inputs = dict(ctx.input)
        for p in io.get("in", []):
            if p["default"] is not None:
                inputs.setdefault(p["name"], literal_value(p["default"]))
        _check(name, io.get("in", []), inputs)
        result = execute(ast, replace(ctx, input=inputs))
        specs = io.get("out", [])
        _check(name, specs, result)
        return {p["name"]: result[p["name"]] for p in specs if p["name"] in result} if specs else result

    return define_hwo(name, run)
