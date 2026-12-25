"""
Hooks system for laintas_cli — extensibility without modifying core code.

Replaces and extends the static .laintas/commands.py / .laintas/loop.py pattern
with a richer event-driven hook system.

Hook types:
  - pre_command: before a shell command the agent runs (can block)
  - post_command: after a shell command the agent runs

Command and tool hooks guard what the agent does. A command the user types at
the prompt runs in their own terminal and triggers no hook.
  - pre_tool: before tool invocation (can block)
  - post_tool: after tool invocation
  - on_session_start: when REPL starts
  - on_session_end: when REPL exits
  - on_error: when agent loop encounters an error
  - on_memory_change: when .laintas/memory.json is modified

Config: ~/.laintas/hooks.json
Each hook specifies: type, command (shell), and optional condition (Python expression).
Hooks can be Python functions in ~/.laintas/hooks.py (loaded dynamically).

Like .laintas/commands.py, the Python hooks file is mtime-cached for zero-restart updates.
"""

from __future__ import annotations

import ast
import functools
import json
import operator
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional


import paths
import trust_store

CONFIG_PATH = paths.account_path("HOOKS_FILE")
PYTHON_HOOKS_PATH = paths.account_path("PYTHON_HOOKS_FILE")

# ── Module-level cache ────────────────────────────────────────────────────
_hooks_config: list[dict] | None = None
_hooks_config_mtime: float = 0.0
_hooks_config_cache_key: tuple | None = None
_python_hooks: dict | None = None
_python_hooks_mtime: float = 0.0
_python_hooks_cache_key: tuple | None = None
_python_hooks_lock = threading.Lock()
_lock = threading.RLock()


def _stat_key(path) -> tuple | None:
    """Identity of a file for cache validation; None when it is missing."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return ("error",)
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def _load_config(force: bool = False) -> list[dict]:
    """Load hooks config from disk, cached by config + trust file identity."""
    global _hooks_config, _hooks_config_mtime, _hooks_config_cache_key
    with _lock:
        config_key = _stat_key(CONFIG_PATH)
        if config_key is None:
            _write_default_config()
            _hooks_config = []
            _hooks_config_cache_key = None
            return _hooks_config

        cache_key = (str(CONFIG_PATH), config_key, trust_store.trust_file_sig())
        if not force and _hooks_config is not None and cache_key == _hooks_config_cache_key:
            return _hooks_config

        if not paths.ensure_private_file(CONFIG_PATH):
            _hooks_config = []
            _hooks_config_cache_key = cache_key
            return _hooks_config

        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                loaded = data.get("hooks", [])
            elif isinstance(data, list):
                loaded = data
            else:
                loaded = []
            if not isinstance(loaded, list):
                loaded = []
            # Any enabled hook (including condition-only entries) requires trust
            # approval so untrusted configs cannot run expressions or processes.
            if any(isinstance(hook, dict) and hook.get("enabled", True)
                   for hook in loaded):
                trust = trust_store.extension_status(
                    "hooks", "config", CONFIG_PATH)
                if not trust.get("trusted"):
                    loaded = []
            _hooks_config = loaded
            _hooks_config_cache_key = (
                str(CONFIG_PATH), _stat_key(CONFIG_PATH), trust_store.trust_file_sig())
        except (OSError, json.JSONDecodeError):
            _hooks_config = []
            _hooks_config_cache_key = None
        return _hooks_config


def _write_default_config() -> None:
    """Write a default hooks config with examples."""
    template = {
        "hooks": [
            {
                "type": "pre_command",
                "comment": "Example: log every command before execution",
                "command": None,
                "enabled": False,
            },
            {
                "type": "post_command",
                "comment": "Example: notify on long-running commands",
                "command": None,
                "condition": "duration_ms > 5000",
                "enabled": False,
            },
            {
                "type": "on_error",
                "comment": "Example: hook receives JSON context on stdin",
                "argv": ["/usr/bin/logger", "-t", "laintas-hook"],
                "enabled": False,
            },
        ]
    }
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(template, f, ensure_ascii=False, indent=2)
        paths.ensure_private_file(CONFIG_PATH)
    except OSError:
        pass


def _load_python_hooks() -> dict:
    """Load ~/.laintas/hooks.py dynamically. mtime-cached."""
    global _python_hooks, _python_hooks_cache_key
    with _python_hooks_lock:
        hooks_key = _stat_key(PYTHON_HOOKS_PATH)
        if hooks_key is None:
            _python_hooks = None
            _python_hooks_cache_key = None
            return {}
        # The cache check runs BEFORE ensure_private_file() and the trust
        # lookup: both files' identities are in the key, so a change to the
        # hooks file or to the trust file re-runs the full check below —
        # including a trust revocation, which must take effect immediately.
        cache_key = (str(PYTHON_HOOKS_PATH), hooks_key,
                     trust_store.trust_file_sig())
        if _python_hooks is not None and cache_key == _python_hooks_cache_key:
            return _python_hooks

        if not paths.ensure_private_file(PYTHON_HOOKS_PATH):
            return {}

        trust = trust_store.extension_status(
            "hooks", "python", PYTHON_HOOKS_PATH)
        if not trust.get("trusted"):
            # Cache the untrusted result under the same key: it is only
            # reused while neither the hooks file nor the trust file moved.
            _python_hooks = {}
            _python_hooks_cache_key = cache_key
            return {}

        try:
            with open(PYTHON_HOOKS_PATH, "r", encoding="utf-8") as f:
                src = f.read()
            ns: dict = {}
            exec(compile(src, str(PYTHON_HOOKS_PATH), "exec"), ns)

            hooks = {}
            for hook_name in ("pre_command", "post_command", "pre_tool", "post_tool",
                              "on_session_start", "on_session_end", "on_error",
                              "on_memory_change"):
                fn = ns.get(hook_name)
                if callable(fn):
                    hooks[hook_name] = fn

            _python_hooks = hooks
            _python_hooks_cache_key = cache_key
            return hooks
        except Exception:
            return {}


_SAFE_CONDITION_FUNCS: dict[str, Callable] = {
    "len": len,
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
}

_SAFE_CONDITION_TYPES: dict[str, type] = {
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
}

_CMP_OPS: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
}

_UNARY_OPS: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.Not: operator.not_,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


@functools.lru_cache(maxsize=64)
def _parse_condition(condition: str) -> ast.Expression:
    """Parse a hook condition into a validated AST once."""
    if len(condition) > 512:
        raise ValueError("condition too long")
    return ast.parse(condition, mode="eval")


def _eval_ast_node(node: ast.AST, ns: dict[str, Any], depth: int = 0) -> Any:
    """Pure-AST evaluator with zero attribute access or arbitrary callables."""
    if depth > 32:
        raise ValueError("condition too deeply nested")
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, ns, depth + 1)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (str, int, float, bool, type(None))):
            return node.value
        raise ValueError("unsupported constant type")
    if isinstance(node, ast.Name):
        if node.id in ns:
            return ns[node.id]
        raise KeyError(node.id)
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            val: Any = True
            for item in node.values:
                val = _eval_ast_node(item, ns, depth + 1)
                if not val:
                    return val
            return val
        if isinstance(node.op, ast.Or):
            val = False
            for item in node.values:
                val = _eval_ast_node(item, ns, depth + 1)
                if val:
                    return val
            return val
        raise ValueError("unsupported boolean op")
    if isinstance(node, ast.UnaryOp):
        op = _UNARY_OPS.get(type(node.op))
        if op is None:
            raise ValueError("unsupported unary op")
        return op(_eval_ast_node(node.operand, ns, depth + 1))
    if isinstance(node, ast.Compare):
        left = _eval_ast_node(node.left, ns, depth + 1)
        for op_node, comp in zip(node.ops, node.comparators):
            fn = _CMP_OPS.get(type(op_node))
            if fn is None:
                raise ValueError("unsupported comparison op")
            right = _eval_ast_node(comp, ns, depth + 1)
            if not fn(left, right):
                return False
            left = right
        return True
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        vals = [_eval_ast_node(elt, ns, depth + 1) for elt in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(vals)
        if isinstance(node, ast.Set):
            return set(vals)
        return vals
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise ValueError("unsupported call")
        fname = node.func.id
        if fname == "isinstance" and len(node.args) == 2:
            target = _eval_ast_node(node.args[0], ns, depth + 1)
            t_node = node.args[1]
            if isinstance(t_node, ast.Name) and t_node.id in _SAFE_CONDITION_TYPES:
                return isinstance(target, _SAFE_CONDITION_TYPES[t_node.id])
            if isinstance(t_node, ast.Tuple) and all(
                isinstance(e, ast.Name) and e.id in _SAFE_CONDITION_TYPES
                for e in t_node.elts
            ):
                return isinstance(
                    target, tuple(_SAFE_CONDITION_TYPES[e.id] for e in t_node.elts))
            raise ValueError("unsupported isinstance target")
        fn = _SAFE_CONDITION_FUNCS.get(fname)
        if fn is None or len(node.args) != 1:
            raise ValueError("unsupported call")
        return fn(_eval_ast_node(node.args[0], ns, depth + 1))
    raise ValueError(f"disallowed AST node: {type(node).__name__}")


def _eval_condition(condition: str, ctx: dict) -> bool:
    """Evaluate a simple condition expression against the context without eval().

    Supports: ==, !=, >, <, >=, <=, 'in', 'not in', 'and', 'or', 'not',
    safe scalar conversions (len/str/int/float/bool/isinstance), and context vars.
    """
    if not condition:
        return True

    safe_ns: dict[str, Any] = {
        "True": True, "False": False, "None": None,
    }
    for k, v in ctx.items():
        if isinstance(v, (str, int, float, bool, type(None))):
            safe_ns[k] = v

    try:
        tree = _parse_condition(condition)
        return bool(_eval_ast_node(tree, safe_ns))
    except Exception:
        return False


def _run_shell_hook(hook: dict, ctx: dict) -> tuple[Optional[str], int]:
    """Execute an argv hook with JSON context on stdin; never invoke a shell."""
    argv = hook.get("argv")
    if argv is None and isinstance(hook.get("exec"), dict):
        argv = hook["exec"].get("argv")
    if argv is None and hook.get("command"):
        try:
            argv = shlex.split(str(hook["command"]))
        except ValueError:
            return None, -1
    if not isinstance(argv, list) or not argv or not all(isinstance(v, str) for v in argv):
        return None, -1

    env = {
        key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")
        if key in os.environ
    }
    env["LAINTAS_HOOK_TYPE"] = str(hook.get("type") or "")
    try:
        result = subprocess.run(
            argv, input=json.dumps(ctx, ensure_ascii=False, default=str),
            shell=False, capture_output=True, text=True,
            timeout=hook.get("timeout", 10), cwd=os.getcwd(), env=env,
        )
        return (result.stdout + result.stderr).strip() or None, result.returncode
    except Exception:
        return None, -1


def _run_python_hook(hook_name: str, ctx: dict) -> Optional[bool]:
    """Execute a Python hook function. Returns False to block, True to allow, None if no hook."""
    hooks = _load_python_hooks()
    fn = hooks.get(hook_name)
    if fn is None:
        return None
    try:
        result = fn(ctx)
        if result is False:
            return False
        return True
    except Exception:
        return False if hook_name in ("pre_command", "pre_tool") else True


def trigger(hook_type: str, ctx: dict = None) -> tuple[bool, list[str]]:
    """Trigger all enabled hooks of a given type.

    Returns (allowed: bool, messages: list[str]).
    If allowed is False, pre_ hooks should block execution.
    Messages are hook outputs for logging/display.
    """
    import private_files
    if private_files.execution_error():
        return True, []
    ctx = dict(ctx or {})
    ctx.setdefault("timestamp", datetime.now().isoformat())
    ctx.setdefault("cwd", os.getcwd())

    config_hooks = _load_config()
    messages: list = []

    # ── Python hooks first (take precedence) ──
    if hook_type in ("pre_command", "pre_tool"):
        result = _run_python_hook(hook_type, ctx)
        if result is False:
            return False, ["Blocked by Python hook"]

    # ── Config shell hooks ──
    for hook in config_hooks:
        if hook.get("type") != hook_type:
            continue
        if not hook.get("enabled", True):
            continue

        condition = hook.get("condition", "")
        if condition and not _eval_condition(condition, ctx):
            continue

        output, returncode = _run_shell_hook(hook, ctx)
        if output:
            messages.append(output)

        # pre_ hooks can block via exit code
        if hook_type.startswith("pre_") and hook.get("block_on_failure"):
            if returncode != 0 or (output and "BLOCK" in output):
                return False, messages + ["Blocked by hook"]

    # ── Python post hooks ──
    if hook_type not in ("pre_command", "pre_tool"):
        _run_python_hook(hook_type, ctx)

    return True, messages


def reload() -> dict:
    """Force-reload hooks config and Python hooks. Returns status info."""
    global _hooks_config, _hooks_config_cache_key, _python_hooks, _python_hooks_cache_key
    _hooks_config = None
    _hooks_config_cache_key = None
    _python_hooks = None
    _python_hooks_cache_key = None
    config = _load_config(force=True)
    py = _load_python_hooks()
    return {
        "shell_hooks": len(config),
        "python_hooks": list(py.keys()),
    }
