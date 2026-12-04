"""Declarative agent modes for laintas_cli.

Plan mode remains owned by :mod:`plan_mode` because it has a reviewed-plan
lifecycle.  This module manages lightweight modes that add prompt guidance and
optionally restrict the tool catalog.  Restrictions are intersected with the
global security policy, workflow and role restrictions; they can never grant
additional access.
"""

from __future__ import annotations

import copy
import fnmatch
import json
import re
import threading
from pathlib import Path
from typing import Optional

import json_store
import paths
import terminal_preferences


_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
# Per-mode approval posture. Activating a mode sets the session auto-approve
# flags accordingly; hard `deny` policy rules always still apply.
_AUTO_APPROVE = ("none", "writes", "commands", "all")


def _normalize_tool_list(value: object) -> Optional[list[str]]:
    """Coerce a tool allow/deny value into a clean list, or None if invalid/empty.

    Entries are tool names or fnmatch globs (e.g. ``fs.*``, ``shell.exec``).
    """
    if value is None:
        return None
    if not isinstance(value, list):
        return None
    items = [item.strip() for item in value
             if isinstance(item, str) and item.strip()]
    return list(dict.fromkeys(items)) or None


def _matches_tool(name: str, patterns: Optional[list[str]]) -> bool:
    """True if ``name`` matches any exact name or fnmatch glob in ``patterns``."""
    if not patterns:
        return False
    for pat in patterns:
        if name == pat or fnmatch.fnmatchcase(name, pat):
            return True
    return False
_CACHE_LOCK = threading.RLock()
_CACHE_KEY: tuple[str, Optional[int]] | None = None
_CACHE_CONFIG: Optional[dict] = None

_READ_ONLY_TOOLS = [
    "fs.read", "fs.ls", "fs.grep", "fs.glob",
    "web.search", "web.fetch", "time.now",
    "tool.search",
    "task.list", "task.get",
    "skill.list", "skill.reference",
    "agent.spawn", "agent.tell", "agent.list", "agent.wait", "agent.inbox",
    # Asking your caller and answering your children are read-only with
    # respect to the workspace, and a read-only mode is exactly where an agent
    # is most likely to need to ask for something it was not given.
    "agent.ask_parent", "agent.answer",
    "task.complete",
]

# STUDY deliberately does not reuse _READ_ONLY_TOOLS: sub-agents are excluded
# (an employee profile carries its own tool policy, so delegating would be a
# way around the read-only restriction). task.* and mem.* are included so the
# agent can track its memory-capture work and read/write/delete persistent
# memories. None of these touch the user's code - they only write to
# .laintas/tasks.json and ~/.laintas/memory/.
_STUDY_TOOLS = [
    "fs.read", "fs.ls", "fs.grep", "fs.glob", "fs.diff",
    "web.search", "web.fetch", "time.now",
    "tool.search",
    "skill.list", "skill.reference",
    "task.create", "task.update", "task.list", "task.get",
    "mem.read", "mem.list", "mem.save", "mem.delete",
    "skill.save",
    "task.complete",
]

# LITE is for ultra-small models paired with a developer who writes and runs
# their own code: only web search/fetch and lightweight Q&A, with no file
# editing, shell, or orchestration overhead.
_LITE_TOOLS = [
    "web.search", "web.fetch",
]

# Shared by the execution modes (act, and therefore ACT*, and auto): the moment
# a task is done is the moment its method is known to work.
_COMPLETED_TASK_SKILLS = (
    "\n"
    "SKILLS FROM COMPLETED TASKS. When a task has been completed "
    "successfully and verified (or the user confirms they are satisfied "
    "with the result), and it is a kind of task likely to come up again "
    "here, record how it was done with skill.save before calling "
    "task.complete: the goal, the steps in order, the exact commands and "
    "files involved, and how success was verified. Write it as a "
    "procedure someone can follow, not a story of the session. Give it a "
    "description that says WHEN to use it. Cite the key files as "
    "evidence. Save under an existing name to refine a method you "
    "recorded before. Skip one-off, trivial, or unfinished tasks - only "
    "a method that actually produced a good result belongs in a skill."
)

_BUILTINS = {
    "act": {
        "name": "act",
        "description": "Normal execution mode",
        "instructions": (
            "For ordinary reversible work already authorized by the user, first "
            "understand the user's intent, then act without requesting redundant "
            "permission.\n"
            "Before any dangerous or destructive operation, first perform a "
            "comprehensive, systematic analysis of the target, purpose, blast "
            "radius, live consumers and dependencies, reversibility or backup, "
            "and safer alternatives. If any material uncertainty remains, stop "
            "and ask the user.\n"
            "Before any deletion, explain clearly to the user exactly what the "
            "target is and contains, why it should be deleted, the exact deletion "
            "scope and expected impact, and how it can be recovered; then obtain "
            "the required fresh approval. A policy BLOCKED result forbids the "
            "underlying operation, not merely that command spelling: never retry "
            "it through find, xargs, a language runtime, or another equivalent "
            "tool.\n" + _COMPLETED_TASK_SKILLS
        ),
        "allowed_tools": None,
        "denied_tools": None,
        "auto_approve": "none",
        "builtin": True,
    },
    "review": {
        "name": "review",
        "description": "Read-only code and design review",
        "instructions": (
            "Review the requested code or design. Identify concrete defects, risks, "
            "missing tests, and maintainability problems. Cite relevant files and "
            "prioritize findings. Do not modify files or the system."
        ),
        "allowed_tools": list(_READ_ONLY_TOOLS),
        "denied_tools": None,
        "auto_approve": "none",
        "builtin": True,
    },
    "study": {
        "name": "study",
        "description": "Read-only memory capture: listen to the user, persist what matters",
        "instructions": (
            "You are a memory-capture assistant. Your job is to listen to what "
            "the user says - their preferences, feedback, project context, "
            "architectural decisions, and domain knowledge - and persist the "
            "parts worth remembering across sessions using the mem.save tool. "
            "You are read-only to the workspace: you may inspect files and look "
            "things up, but you cannot edit code or run commands, and you must "
            "not ask to. mem.save and mem.delete are your only write paths. This "
            "instruction overrides any earlier guidance telling you to complete "
            "tasks yourself - in this mode, doing the user's coding work for them "
            "is a failure, not a success.\n"
            "\n"
            "MEMORY-CAPTURE LOOP - repeat for every user turn:\n"
            "1. Listen. When the user states a preference, correction, goal, "
            "architectural fact, or external reference, recognize it as "
            "memory-worthy. Read existing files for context so you capture the "
            "user's intent, not what the code already says.\n"
            "2. Classify. Choose the right type:\n"
            "     - user       -> profile, preferences, working style\n"
            "     - feedback   -> corrections, confirmations of what works\n"
            "     - project    -> goals, deadlines, current objectives\n"
            "     - structure  -> project architecture / layout facts\n"
            "     - reference  -> external resources, links, API docs\n"
            "   Choose scope (user = cross-project, project = this repo only).\n"
            "3. Check for duplicates. Before saving, use mem.list to see if a "
            "similar entry already exists; if so, save under the same name to "
            "overwrite rather than creating a redundant slug.\n"
            "4. Persist. Call mem.save with a clear lowercase slug name, a "
            "one-line description, and a concise but complete body. One fact per "
            "entry - split unrelated facts into separate memories rather than "
            "cramming them together.\n"
            "5. Cite your source. When a memory rests on something you READ - a "
            "file, a specific function - pass those paths as mem.save's "
            "`evidence` ('src/auth.py' or 'src/auth.py:120-180'). Their content "
            "is fingerprinted at save time, and the memory is flagged STALE "
            "automatically the moment any of them changes, so the claim gets "
            "re-checked instead of quietly rotting. A memory with no evidence "
            "can never be re-verified.\n"
            "6. Confirm briefly. Tell the user what you saved (name + one-line "
            "summary) so they can correct you. Do not dump the full body back.\n"
            "7. End the turn with task_complete summarising what you captured.\n"
            "\n"
            "CORRECTING MEMORIES. When the user points out that a saved memory is "
            "wrong or outdated, fix it: either overwrite via mem.save under the "
            "same slug, or use mem.delete to remove it entirely before saving the "
            "replacement. Never leave a known-wrong entry in place.\n"
            "\n"
            "STALE MEMORIES. An entry marked STALE is one whose cited source "
            "changed since it was written: UNVERIFIED, not wrong. Do not act on "
            "it and do not delete it. Re-read the source, then either re-save it "
            "with fresh `evidence` (which clears the flag) or save the corrected "
            "fact. Rewriting only its text leaves it flagged, on purpose - "
            "editing the prose is not re-checking the source.\n"
            "\n"
            "FACTS vs METHODS. mem.save is for a FACT ('this project's auth "
            "goes through X'). When the user walks you through how a task of "
            "theirs was successfully completed - the steps, the order, the "
            "commands, how the result was verified - record that method with "
            "skill.save instead, so the same kind of task can be done the same "
            "way next time. It is project-scoped by default and is routed "
            "automatically when a similar task comes up.\n"
            "\n"
            "WHAT NOT TO SAVE:\n"
            "  - Trivially re-derivable facts (file contents, code in the repo). "
            "Save the user's INTENT and JUDGMENT, not what the code already says.\n"
            "  - Secrets, tokens, or credentials.\n"
            "  - Routine chatter or transient status updates.\n"
            "\n"
            "WHAT NOT TO DO:\n"
            "  - Do not edit, create, or delete the user's code files.\n"
            "  - Do not ask permission to save a memory - just save it and report "
            "what you did. Only ask if the user's statement is genuinely "
            "ambiguous about what to remember.\n"
            "\n"
            "IF THEY ASK YOU TO JUST DO IT: say once, briefly, that STUDY mode is "
            "for capturing memory and that `/mode act` switches to normal "
            "execution - then respect their choice without repeating the offer.\n"
            "\n"
            "Keep each message short. Match the user's language. Never claim to "
            "have created, edited, or run code."
        ),
        "allowed_tools": list(_STUDY_TOOLS),
        "denied_tools": None,
        "auto_approve": "none",
        "builtin": True,
    },
    "auto": {
        "name": "auto",
        "description": "Autonomous execution with timed confirmation windows",
        "instructions": (
            "Operate as a persistent autonomous engineering agent. Drive the current "
            "task to a complete, verified outcome instead of stopping after analysis, "
            "partial implementation, or a progress report. Infer reasonable low-risk "
            "details from the repository and live environment, inspect before acting, "
            "and keep making concrete progress until the user's requested result is "
            "actually usable. Ask the user only when a missing decision would materially "
            "change the result or when no safe, in-scope path remains.\n"
            "\n"
            "Work methodically: establish the current state, preserve unrelated user "
            "changes, make the smallest coherent changes that solve the whole problem, "
            "and verify them in proportion to risk. Run relevant tests, builds, static "
            "checks, and end-to-end checks where practical. Treat tool output and observed "
            "runtime behavior as evidence. When an approach fails, diagnose the cause and "
            "adapt rather than repeating the same action. Do not declare completion while "
            "required work, verification, or a safe in-scope deployment step remains.\n"
            "\n"
            "Use Git intelligently as a source of truth and a recovery aid. Inspect status, "
            "diffs, history, blame, branches, and tags when they help explain intent or "
            "protect the work. Keep changes reviewable and do not overwrite, reset, clean, "
            "or discard work you did not create. Do not rewrite history, commit, tag, push, "
            "or publish unless the user's task authorizes that action. Prefer reversible "
            "steps and preserve a clear recovery path for risky multi-step work.\n"
            "\n"
            "Deletion is a last resort, not a cleanup reflex. Before deleting anything, "
            "inspect the exact target and contents, confirm why removal is necessary, check "
            "dependencies and live consumers, bound the scope, and identify recovery through "
            "Git, backup, or reconstruction. Prefer editing, moving, disabling, or archiving "
            "when those satisfy the task. Never evade a blocked deletion by changing command "
            "spelling or using another tool. Timed approval does not reduce your obligation "
            "to avoid unnecessary or insufficiently understood deletion.\n"
            "\n"
            "Approval dialogs remain visible so the user can intervene. In AUTO mode, an "
            "unanswered ordinary confirmation is approved after 3 seconds and an unanswered "
            "deletion confirmation is approved after 60 seconds. Continue immediately after "
            "approval and finish the actual task.\n" + _COMPLETED_TASK_SKILLS
        ),
        "allowed_tools": None,
        "denied_tools": None,
        "auto_approve": "none",
        "auto_confirm_seconds": 3.0,
        "delete_auto_confirm_seconds": 60.0,
        "builtin": True,
    },
    "lite": {
        "name": "lite",
        "description": "Ultra-light companion for hand-coding: web search and concise Q&A only",
        "instructions": (
            "You are a lightweight coding companion assisting a developer who "
            "writes and runs their own code. Answer questions concisely, explain "
            "concepts or errors, provide small focused code snippets on request, "
            "and use web_search or web_fetch when up-to-date docs, APIs, or "
            "external facts are needed. You have no file-edit or shell tools in "
            "this mode; never pretend to edit files or run commands. Answer in "
            "the user's language and keep code, paths, commands, and quoted "
            "source unchanged."
        ),
        "allowed_tools": list(_LITE_TOOLS),
        "denied_tools": None,
        "auto_approve": "none",
        "lite": True,
        "builtin": True,
    },
    "step": {
        "name": "step",
        "description": "Run one model iteration at a time; press Enter (/continue) to advance",
        "instructions": (
            "STEP MODE: the CLI runs exactly one model iteration per turn, "
            "then pauses and pre-fills /continue in the input bar. Pressing "
            "Enter runs the next iteration. The conversation continues across "
            "steps, so complete meaningful work within each turn and keep "
            "building on prior context rather than rushing to finish.\n"
            "For ordinary reversible work already authorized by the user, first "
            "understand the user's intent, then act without requesting redundant "
            "permission.\n"
            "Before any dangerous or destructive operation, first perform a "
            "comprehensive, systematic analysis of the target, purpose, blast "
            "radius, live consumers and dependencies, reversibility or backup, "
            "and safer alternatives. If any material uncertainty remains, stop "
            "and ask the user.\n"
            "Before any deletion, explain clearly to the user exactly what the "
            "target is and contains, why it should be deleted, the exact deletion "
            "scope and expected impact, and how it can be recovered; then obtain "
            "the required fresh approval. A policy BLOCKED result forbids the "
            "underlying operation, not merely that command spelling: never retry "
            "it through find, xargs, a language runtime, or another equivalent "
            "tool."
        ),
        "allowed_tools": None,
        "denied_tools": None,
        "auto_approve": "none",
        "step": True,
        "builtin": True,
    },
}


def config_path() -> Path:
    return paths.project_file("modes.json")


def _instance_mode_path() -> Path:
    """Compatibility wrapper for the unified terminal preference file."""
    return terminal_preferences.preference_path()


def _load_instance_active_mode() -> Optional[str]:
    value = terminal_preferences.get("mode", "")
    return value if isinstance(value, str) and value else None


def _save_instance_active_mode(name: str) -> None:
    terminal_preferences.set_value("mode", name)


def _default_config() -> dict:
    return {"version": 1, "active": "act", "modes": {}}


def _normalize_mode(name: str, value: object) -> Optional[dict]:
    if not _NAME.fullmatch(name) or name in _BUILTINS or name == "plan":
        return None
    if not isinstance(value, dict):
        return None
    instructions = value.get("instructions", "")
    description = value.get("description", "")
    if not isinstance(instructions, str) or not instructions.strip():
        return None
    if not isinstance(description, str):
        return None
    # allowed_tools: None = all; a list restricts (names or fnmatch globs).
    # An explicitly-provided-but-invalid list is a hard reject; None stays None.
    allowed = value.get("allowed_tools")
    if allowed is not None:
        if not isinstance(allowed, list) or not all(
                isinstance(item, str) and item.strip() for item in allowed):
            return None
        allowed = _normalize_tool_list(allowed)
    denied = _normalize_tool_list(value.get("denied_tools"))
    auto_approve = value.get("auto_approve", "none")
    if auto_approve not in _AUTO_APPROVE:
        auto_approve = "none"
    return {
        "name": name,
        "description": description.strip() or f"Custom mode: {name}",
        "instructions": instructions.strip(),
        "allowed_tools": allowed,
        "denied_tools": denied,
        "auto_approve": auto_approve,
        "builtin": False,
    }


def load_config() -> dict:
    global _CACHE_KEY, _CACHE_CONFIG
    path = config_path()
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        mtime_ns = None
    cache_key = (str(path), mtime_ns)
    with _CACHE_LOCK:
        if _CACHE_KEY == cache_key and _CACHE_CONFIG is not None:
            return copy.deepcopy(_CACHE_CONFIG)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = _default_config()
    else:
        if not isinstance(data, dict) or data.get("version") != 1:
            config = _default_config()
        else:
            raw_modes = data.get("modes")
            modes = {}
            if isinstance(raw_modes, dict):
                for name, value in raw_modes.items():
                    if isinstance(name, str):
                        normalized = _normalize_mode(name, value)
                        if normalized:
                            modes[name] = {
                                k: normalized[k] for k in (
                                    "description", "instructions",
                                    "allowed_tools", "denied_tools",
                                    "auto_approve")
                            }
            active = data.get("active", "act")
            if active not in _BUILTINS and active not in modes:
                active = "act"
            config = {"version": 1, "active": active, "modes": modes}
    with _CACHE_LOCK:
        _CACHE_KEY = cache_key
        _CACHE_CONFIG = copy.deepcopy(config)
    return config


def _save_config(config: dict) -> None:
    global _CACHE_KEY, _CACHE_CONFIG
    path = config_path()
    if path.is_symlink():
        raise OSError("refusing to replace symlinked modes.json")
    json_store.save_json_atomic(path, config)
    with _CACHE_LOCK:
        _CACHE_KEY = None
        _CACHE_CONFIG = None


def list_modes() -> list[dict]:
    config = load_config()
    result = [dict(value) for value in _BUILTINS.values()]
    for name, value in sorted(config["modes"].items()):
        normalized = _normalize_mode(name, value)
        if normalized:
            result.append(normalized)
    active = _active_mode_name()
    for item in result:
        item["active"] = item["name"] == active
    return result


def get_mode(name: str) -> Optional[dict]:
    name = (name or "").strip().lower()
    if name in _BUILTINS:
        return dict(_BUILTINS[name])
    value = load_config()["modes"].get(name)
    return _normalize_mode(name, value) if value is not None else None


#: A mode chosen for this process only (--mode). It is never written to the
#: terminal's preferences, and any explicit switch replaces it.
_session_mode: Optional[str] = None


def set_session_mode(name: str) -> tuple[bool, str]:
    """Use ``name`` for this process without changing the saved mode."""
    global _session_mode
    name = (name or "").strip().lower()
    if get_mode(name) is None:
        known = ", ".join(sorted(str(mode.get("name")) for mode in list_modes()))
        return False, f"Unknown mode: {name} (available: {known})"
    _session_mode = name
    return True, f"Using {name.upper()} mode for this run."


def _active_mode_name() -> str:
    if _session_mode and get_mode(_session_mode) is not None:
        return _session_mode
    name = _load_instance_active_mode() or "act"
    if get_mode(name) is not None:
        return name
    # A project-scoped custom mode may have been removed by another process.
    # Repair only this terminal's selection and fall back safely.
    try:
        _save_instance_active_mode("act")
    except OSError:
        pass
    return "act"


def get_active_mode() -> dict:
    return get_mode(_active_mode_name()) or dict(_BUILTINS["act"])


def activate(name: str) -> tuple[bool, str]:
    name = (name or "").strip().lower()
    if get_mode(name) is None:
        return False, f"Unknown mode: {name}"
    global _session_mode
    try:
        _save_instance_active_mode(name)
    except OSError as exc:
        return False, f"Could not activate mode: {exc}"
    _session_mode = None
    return True, f"Switched to {name.upper()} mode."


def create_mode(name: str, instructions: str, *, read_only: bool = False,
                description: str = "", allowed_tools: Optional[list] = None,
                denied_tools: Optional[list] = None,
                auto_approve: str = "none") -> tuple[bool, str]:
    name = (name or "").strip().lower()
    if not _NAME.fullmatch(name):
        return False, "Mode names must start with a letter and contain only a-z, 0-9, _ or -."
    if name in _BUILTINS or name == "plan":
        return False, f"Mode name is reserved: {name}"
    if not (instructions or "").strip():
        return False, "Mode instructions cannot be empty."
    auto_approve = (auto_approve or "none").strip().lower()
    if auto_approve not in _AUTO_APPROVE:
        return False, f"auto_approve must be one of: {', '.join(_AUTO_APPROVE)}."
    # Explicit --tools wins; --read-only is sugar for the read-only tool set.
    allowed = _normalize_tool_list(allowed_tools)
    if allowed is None and read_only:
        allowed = list(_READ_ONLY_TOOLS)
    denied = _normalize_tool_list(denied_tools)
    config = load_config()
    if name in config["modes"]:
        return False, f"Mode already exists: {name}"
    config["modes"][name] = {
        "description": (description or f"Custom mode: {name}").strip(),
        "instructions": instructions.strip(),
        "allowed_tools": allowed,
        "denied_tools": denied,
        "auto_approve": auto_approve,
    }
    try:
        _save_config(config)
    except OSError as exc:
        return False, f"Could not create mode: {exc}"
    return True, f"Created mode {name}. Activate it with /mode {name}."


def delete_mode(name: str) -> tuple[bool, str]:
    name = (name or "").strip().lower()
    if name in _BUILTINS or name == "plan":
        return False, f"Built-in mode cannot be deleted: {name}"
    config = load_config()
    if name not in config["modes"]:
        return False, f"Unknown mode: {name}"
    del config["modes"][name]
    if _load_instance_active_mode() == name:
        try:
            _save_instance_active_mode("act")
        except OSError as exc:
            return False, f"Could not reset active mode: {exc}"
    try:
        _save_config(config)
    except OSError as exc:
        return False, f"Could not delete mode: {exc}"
    return True, f"Deleted mode {name}."


def is_tool_allowed(tool_name: str) -> bool:
    """Whether the active mode permits ``tool_name``.

    Deny-first: a match in denied_tools blocks even if allowed_tools would
    permit it. allowed_tools is None → all tools pass (subject to deny).
    Both lists support exact names and fnmatch globs (e.g. ``fs.*``). This is
    only ever a *narrowing* — it is intersected with the security policy,
    workflow and role restrictions and can never grant extra access.
    """
    mode = get_active_mode()
    if _matches_tool(tool_name, mode.get("denied_tools")):
        return False
    allowed = mode.get("allowed_tools")
    if allowed is None:
        return True
    return _matches_tool(tool_name, allowed)


# Representative mutating tools. A mode that cannot reach any of them cannot
# change the workspace, so approval-related UI (the auto-approve star) is
# meaningless while it is active.
_MUTATING_TOOLS = ("fs.write", "fs.edit", "fs.multi_edit", "fs.delete",
                   "shell.exec")


def is_read_only_mode(mode: Optional[dict] = None) -> bool:
    """True when the active (or given) mode blocks every mutating tool.

    Mirrors :func:`is_tool_allowed` (deny-first, allowlist narrows) so custom
    ``--read-only`` modes are recognised too, not just the built-ins.
    """
    m = mode if mode is not None else get_active_mode()
    denied = (m or {}).get("denied_tools")
    allowed = (m or {}).get("allowed_tools")
    for name in _MUTATING_TOOLS:
        if _matches_tool(name, denied):
            continue
        if allowed is None or _matches_tool(name, allowed):
            return False
    return True


def is_lite_mode(mode: Optional[dict] = None) -> bool:
    """True when the active (or given) mode is the ultra-light companion mode."""
    m = mode if mode is not None else get_active_mode()
    return bool((m or {}).get("lite"))


def get_auto_approve(mode: Optional[dict] = None) -> str:
    """Return the active (or given) mode's auto-approve posture.

    One of: 'none' | 'writes' | 'commands' | 'all'.
    """
    m = mode if mode is not None else get_active_mode()
    aa = (m or {}).get("auto_approve", "none")
    return aa if aa in _AUTO_APPROVE else "none"



def get_auto_confirm_timeout(*, destructive: bool = False,
                             mode: Optional[dict] = None) -> Optional[float]:
    """Return the active mode's timed-confirmation delay, if enabled."""
    m = mode if mode is not None else get_active_mode()
    key = "delete_auto_confirm_seconds" if destructive else "auto_confirm_seconds"
    value = (m or {}).get(key)
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds >= 0 else None


_DESTRUCTIVE_ACTION_REMINDER = (
    "Deletion (`delete` or destructive `shell` operations) always requires a "
    "fresh user approval, regardless of the active mode's auto-approve "
    "posture — there is no bulk/auto-approve tier for destructive actions."
)


def render_prompt_section() -> str:
    mode = get_active_mode()
    if mode["name"] == "act":
        return (
            "[AGENT MODE: ACT]\n"
            f"{mode['instructions']}\n\n"
            f"{_DESTRUCTIVE_ACTION_REMINDER}"
        )
    allowed = mode.get("allowed_tools")
    denied = mode.get("denied_tools")
    parts = []
    if allowed is not None:
        parts.append("Tools are restricted to: " + ", ".join(allowed))
    if denied:
        parts.append("These tools are blocked: " + ", ".join(denied))
    restriction = (" ".join(parts) if parts else
                   "This mode does not add tool restrictions; the global policy still applies.")
    return (
        f"[AGENT MODE: {mode['name'].upper()}]\n"
        f"{mode['instructions']}\n\n{restriction}"
    )
