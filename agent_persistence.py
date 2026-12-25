"""Agent state persistence — survives across sessions.

Each hired agent is serialized to `~/.laintas/agents/<agent_id>.json` after
significant state changes. Home-terminal membership and an optional deployment
lease are distinct; closing a home terminal reparents an undeployed employee,
while closing its active deployment terminal ends that deployed identity.

Threading model:
- Only the process that owns the agent (parent for pool agents, child for
  deployed agents inside a sub-terminal) writes the file.
- Other processes treat the file as read-only metadata.
- Writes are atomic via tmp-file + os.replace.

What is persisted:
- id, name, role, depth, parent_id
- home_terminal, optional deployment_terminal, immutable base model/provider
- chat_history, state (shortTermMemory / lastReply / lastOutput)
- employee profile, tool policy, assignment history
- created_at, last_saved

What is NOT persisted (runtime-only):
- inbox (Queue), thread, abort_event, status, child_ids
"""

from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from agent_loop import AgentInfo


import json_store
import paths

AGENTS_DIR = paths.account_path("AGENTS_DIR")
_MAX_HISTORY_TURNS = 200  # truncate older turns to keep files manageable


def _ensure_dir() -> None:
    AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(AGENTS_DIR, 0o700)
    except OSError:
        pass


# A process may store one agent under a different file. An application
# sub-terminal's primary is "primary" to every in-process lookup, but its
# conversation belongs to that application in that folder, not to the global
# primary.json every other CLI also writes.
_ID_ALIASES: dict[str, str] = {}


def set_storage_alias(agent_id: str, stored_as: Optional[str]) -> None:
    """Persist ``agent_id`` under ``stored_as`` in this process (None clears)."""
    if stored_as:
        _ID_ALIASES[agent_id] = stored_as
    else:
        _ID_ALIASES.pop(agent_id, None)


def _agent_file(agent_id: str) -> Path:
    return AGENTS_DIR / f"{_ID_ALIASES.get(agent_id, agent_id)}.json"


def _canonical_history(history: list) -> list:
    """The stored form of a snapshot is the kernel's canonical form
    (Context Kernel SPEC §1) — the same items a context takes across
    products. Items the kernel refuses (local roles, malformed calls)
    are kept as they are: a snapshot must never lose a turn over a
    formality, and the restore conversion is safe on both shapes."""
    try:
        import context_kernel as kernel
    except Exception:
        return history
    # canonicalize_item does from_wire + normalize in one deepcopy pass;
    # fall back to the two-step composition on an older kernel.
    canonicalize = getattr(kernel, "canonicalize_item", None)
    out = []
    for item in history:
        if not isinstance(item, dict):
            out.append(item)
            continue
        try:
            if canonicalize is not None:
                converted = canonicalize(item)
            else:
                converted = kernel.normalize_item(kernel.from_wire(item))
            if (isinstance(converted, dict)
                    and converted.get("reasoning_content")
                    and not converted.get("reasoning")):
                converted["reasoning"] = converted.pop("reasoning_content")
            out.append(converted)
        except Exception:
            out.append(item)
    return out


def _restored_history(data: dict) -> list:
    """Canonical snapshots go back through to_wire_lossless — the
    same conversion a received context lands with. Files written
    before the canonical form carry wire history and pass through."""
    history = list(data["chat_history"])
    if data.get("history_form") != "canonical":
        return history
    try:
        import context_kernel as kernel
    except Exception:
        return history
    out = []
    for item in history:
        try:
            out.append(kernel.to_wire_lossless(item))
        except Exception:
            out.append(item)
    return out


def save_agent_state(agent: "AgentInfo") -> bool:
    """Atomically write agent state to disk. Returns True on success."""
    if getattr(agent, "remote_terminal", ""):
        return True
    try:
        _ensure_dir()
    except OSError:
        return False

    history = list(getattr(agent, "chat_history", []) or [])
    if len(history) > _MAX_HISTORY_TURNS:
        history = history[-_MAX_HISTORY_TURNS:]
    history = _canonical_history(history)

    # Turn-only bookkeeping stays out of the snapshot: the budget rows
    # carry a full original/compressed copy of the prompt per block, and
    # both keys are rewritten by the next turn's budget pass anyway.
    import copy as _copy
    raw_state = getattr(agent, "state", {}) or {}
    try:
        state = _copy.deepcopy(dict(raw_state))
    except Exception:
        state = dict(raw_state)
    for _key in ("_budget_rows", "_budget_window"):
        state.pop(_key, None)

    data = {
        "schema_version": 2,
        "id": agent.id,
        "name": agent.name,
        "role": getattr(agent, "role", "pool"),
        "depth": getattr(agent, "depth", 0),
        "parent_id": getattr(agent, "_term_original_parent", getattr(agent, "parent_id", None)),
        "parent_terminal": getattr(agent, "parent_terminal", None),
        "deployment_terminal": getattr(agent, "deployment_terminal", None),
        "home_terminal": getattr(agent, "home_terminal", None),
        "stationed_terminal": getattr(agent, "stationed_terminal", None),
        "base_model": getattr(agent, "base_model", ""),
        "base_provider": getattr(agent, "base_provider", ""),
        "chat_history": history,
        "history_form": "canonical",
        "state": state,
        "profile": _serialize_profile(getattr(agent, "profile", None)),
        "assignment_history": list(
            getattr(agent, "assignment_history", []) or [])[-100:],
        "active_assignment": _serialize_assignment(
            getattr(agent, "active_assignment", None)),
        "created_at": getattr(agent, "created_at", time.time()),
        # Lifetime token counters, so /agents still shows what an employee
        # has spent after a restart.
        "usage_tokens": int(getattr(agent, "usage_tokens", 0) or 0),
        "usage_prompt_tokens": int(getattr(agent, "usage_prompt_tokens", 0) or 0),
        "usage_completion_tokens": int(
            getattr(agent, "usage_completion_tokens", 0) or 0),
        "last_saved": time.time(),
    }

    try:
        json_store.save_json_atomic(_agent_file(agent.id), data,
                                    mode=stat.S_IRUSR | stat.S_IWUSR)
        return True
    except (OSError, TypeError, ValueError):
        return False


def load_agent_state(agent_id: str) -> Optional[dict]:
    """Read and return the persisted dict; None if not found or unreadable."""
    data = json_store.load_json(_agent_file(agent_id))
    return data if isinstance(data, dict) else None


def delete_agent_state(agent_id: str) -> bool:
    """Remove the persisted file for an agent. Returns True if it existed."""
    target = _agent_file(agent_id)
    try:
        if target.exists():
            target.unlink()
            return True
    except OSError:
        pass
    return False


def _serialize_profile(profile) -> dict:
    if profile is None:
        return {}
    policy = getattr(profile, "tool_policy", None)
    return {
        "title": getattr(profile, "title", "General Agent"),
        "description": getattr(
            profile, "description", "General-purpose autonomous employee"),
        "specialist_role": getattr(profile, "specialist_role", None),
        "prompt": getattr(profile, "prompt", ""),
        "capability_tags": list(
            getattr(profile, "capability_tags", []) or []),
        "tool_policy": {
            "allowed_tools": (
                list(policy.allowed_tools)
                if policy is not None and policy.allowed_tools is not None
                else None
            ),
            "denied_tools": list(
                getattr(policy, "denied_tools", []) or []),
        },
    }


def _serialize_assignment(assignment) -> Optional[dict]:
    if assignment is None:
        return None
    return {
        key: getattr(assignment, key, None)
        for key in (
            "id", "task", "terminal_name", "status", "created_at",
            "started_at", "completed_at", "result", "error",
        )
    }


def restorable_employee_ids() -> frozenset:
    """Ids of hired employees that a new top-level process should re-register.

    Skips the primary agent (already registered at boot) and any snapshot
    whose recorded role is primary, including /app conversation aliases
    written under a storage alias with id "primary".
    """
    ids = []
    for meta in list_persisted_agents():
        agent_id = str(meta.get("id") or "").strip()
        role = str(meta.get("role") or "")
        if not agent_id or agent_id == "primary" or role == "primary":
            continue
        if role == "subagent":
            continue
        ids.append(agent_id)
    return frozenset(ids)


def list_persisted_agents() -> list[dict]:
    """List all persisted agents (metadata only, chat_history omitted)."""
    if not AGENTS_DIR.exists():
        return []
    out = []
    for p in sorted(AGENTS_DIR.glob("*.json")):
        data = json_store.load_json(p)
        if isinstance(data, dict) and data.get("id"):
            meta = {k: v for k, v in data.items() if k != "chat_history"}
            meta["history_turns"] = len(data.get("chat_history", []))
            out.append(meta)
    return out


def apply_persisted_state(agent: "AgentInfo", data: dict) -> None:
    """Hydrate a freshly registered AgentInfo from a persisted dict.

    Only restores fields that make sense across processes — runtime-only
    fields (inbox, thread, abort_event, status) are left at their defaults.
    """
    for key in ("name", "role", "parent_id", "parent_terminal",
                "deployment_terminal", "home_terminal", "stationed_terminal",
                "base_model", "base_provider", "created_at"):
        if key in data and data[key] is not None:
            try:
                setattr(agent, key, data[key])
            except AttributeError:
                pass
    # L5 (bughunt): depth is persisted (save_agent_state) but was never
    # restored, so a rehydrated deep agent forgot its nesting level —
    # can_spawn/depth-limit checks then treated it as a root agent. Restore
    # it when the file carries a sane value; a fresh registration keeps its
    # own depth when the file does not.
    try:
        saved_depth = int(data.get("depth"))
        if saved_depth >= 0:
            agent.depth = saved_depth
    except (TypeError, ValueError):
        pass
    for key in ("usage_tokens", "usage_prompt_tokens", "usage_completion_tokens"):
        try:
            saved = int(data.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if saved > 0 and hasattr(agent, key):
            setattr(agent, key, saved)
    deployment = data.get("deployment_terminal") or data.get("stationed_terminal")
    if not data.get("schema_version") and data.get("role") == "deployed":
        # Pre-v2 files conflated membership and deployment. Only a legacy
        # explicitly-deployed role may recover deployment from those aliases.
        deployment = (
            deployment or data.get("home_terminal")
            or data.get("parent_terminal")
        )
    if deployment:
        agent.deployment_terminal = deployment
        agent.stationed_terminal = deployment
        if not getattr(agent, "home_terminal", None):
            agent.home_terminal = deployment
    else:
        agent.deployment_terminal = None
        agent.stationed_terminal = None
    if isinstance(data.get("chat_history"), list):
        agent.chat_history = _restored_history(data)
    if isinstance(data.get("state"), dict):
        merged = dict(agent.state or {})
        merged.update(data["state"])
        agent.state = merged
    if str(data.get("role") or "") in {"pool", "deployed"}:
        # Legacy employee files predate the explicit lifecycle marker. Once
        # restored, they follow the deployment terminal just like new hires.
        agent.state.setdefault("_persisted_employee", True)
    profile_data = data.get("profile")
    if isinstance(profile_data, dict) and profile_data:
        # Import lazily to keep this persistence module free of an import cycle.
        from agent_loop import AgentToolPolicy, EmployeeProfile
        policy_data = profile_data.get("tool_policy") or {}
        allowed = policy_data.get("allowed_tools")
        agent.profile = EmployeeProfile(
            title=str(profile_data.get("title") or "General Agent"),
            description=str(profile_data.get("description") or ""),
            specialist_role=profile_data.get("specialist_role") or None,
            prompt=str(profile_data.get("prompt") or ""),
            capability_tags=[str(item) for item in
                             profile_data.get("capability_tags", [])],
            tool_policy=AgentToolPolicy(
                allowed_tools=(
                    [str(item) for item in allowed]
                    if isinstance(allowed, list) else None),
                denied_tools=[str(item) for item in
                              policy_data.get("denied_tools", [])],
            ),
        )
    # Independent of the profile: an agent saved without one (an empty
    # profile serialises as {}) could still be mid-assignment, and nesting this
    # under the profile branch dropped that assignment without a trace.
    active_data = data.get("active_assignment")
    if isinstance(active_data, dict) and active_data.get("id"):
        # A process restart cannot resume the old thread automatically.
        active_data = dict(active_data)
        active_data["status"] = "interrupted"
        agent.assignment_history.append(active_data)
        agent.active_assignment = None
    if isinstance(data.get("assignment_history"), list):
        existing_ids = {
            str(item.get("id")) for item in agent.assignment_history
            if isinstance(item, dict)
        }
        agent.assignment_history.extend(
            item for item in data["assignment_history"]
            if isinstance(item, dict) and str(item.get("id")) not in existing_ids
        )
        agent.assignment_history = agent.assignment_history[-100:]
