"""Step-1 decoupling boundary between laintas-cli's agent orchestration and terminal execution.

Provides a unified TerminalBackend abstraction with two concrete implementations:
  - LegacyTerminalBackend:  wraps existing local SubTerminalSession (default, zero regression).
  - EndloomTerminalBackend: delegates VM/sandbox provisioning, OS-level seat/user management,
                            real PTY sessions, and cross-node mesh tunnels to Endloom.

Select via `LAINTAS_TERMINAL_BACKEND=endloom` (or construct EndloomTerminalBackend directly).
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any, Optional

from endloom_bridge import EndloomClient, EndloomError, EndloomSeatSession


@dataclass(frozen=True)
class TerminalSpawnSpec:
    """Unified specification for launching a sub-terminal or stationing an agent seat."""
    name: str
    command: str = ""
    principal: str = "primary"   # owning agent_id or human user
    role: str = "owner"          # owner (stationed) | guest (pool/subagent) | operator
    access: str = ""             # rw | ro (defaults: owner->rw, guest->ro)
    ttl_seconds: int = 0         # optional lease duration
    workdir: str = ""
    driver: str = "native"       # native | docker | microvm
    image: str = ""
    node: Optional[str] = None   # None/empty = local node; otherwise remote mesh node
    use_tmux: Optional[bool] = None
    destroy_env_on_close: bool = True


class TerminalBackend:
    """Abstract execution backend decoupling AI agents from underlying PTYs/VMs."""

    name: str = "abstract"

    def spawn_terminal(self, spec: TerminalSpawnSpec) -> Any:
        raise NotImplementedError

    def spawn_guest_seat(self, env_name: str, principal: str, *, access: str = "ro",
                         command: str = "", ttl_seconds: int = 0,
                         node: Optional[str] = None) -> Any:
        raise NotImplementedError

    def list_peers(self) -> list[dict[str, Any]]:
        return []


class LegacyTerminalBackend(TerminalBackend):
    """Wraps laintas-cli's existing local SubTerminalSession for 100% backward compatibility."""

    name = "legacy"

    def __init__(self, session_factory=None):
        self._session_factory = session_factory

    def _get_factory(self):
        if self._session_factory is not None:
            return self._session_factory
        import laintas_cli
        return laintas_cli.SubTerminalSession

    def spawn_terminal(self, spec: TerminalSpawnSpec) -> Any:
        factory = self._get_factory()
        cmd = spec.command or os.environ.get("SHELL") or "/bin/bash"
        session = factory(cmd, use_tmux=spec.use_tmux)
        session.start()
        return session

    def spawn_guest_seat(self, env_name: str, principal: str, *, access: str = "ro",
                         command: str = "", ttl_seconds: int = 0,
                         node: Optional[str] = None) -> Any:
        return self.spawn_terminal(TerminalSpawnSpec(
            name=f"{env_name}-{principal}",
            command=command,
            principal=principal,
            role="guest",
            access=access,
            use_tmux=False,
        ))


class EndloomTerminalBackend(TerminalBackend):
    """Delegates isolated environments, VM seat/user management, and mesh PTYs to Endloom."""

    name = "endloom"

    def __init__(self, client: Optional[EndloomClient] = None):
        self.client = client or EndloomClient()

    def spawn_terminal(self, spec: TerminalSpawnSpec) -> EndloomSeatSession:
        # Create isolated env (reusing if it already exists on target node).
        try:
            self.client.create_env(
                spec.name,
                driver=spec.driver or "native",
                image=spec.image,
                workdir=spec.workdir,
                labels={"managed_by": "laintas-cli"},
                node=spec.node,
            )
        except EndloomError as exc:
            if "already exists" not in str(exc):
                raise

        seat = self.client.create_seat(
            spec.name,
            principal=spec.principal or "primary",
            role=spec.role or "owner",
            access=spec.access,
            command=spec.command,
            ttl_seconds=spec.ttl_seconds,
            node=spec.node,
        )
        session = EndloomSeatSession(
            self.client,
            spec.name,
            seat["id"],
            node=spec.node,
            command=spec.command or f"endloom:{(spec.node + '/') if spec.node else ''}{spec.name}/{seat['id']}",
            seat_info=seat,
            destroy_on_close=spec.destroy_env_on_close,
        )
        session.start()
        return session

    def spawn_guest_seat(self, env_name: str, principal: str, *, access: str = "ro",
                         command: str = "", ttl_seconds: int = 0,
                         node: Optional[str] = None) -> EndloomSeatSession:
        seat = self.client.create_seat(
            env_name,
            principal=principal,
            role="guest",
            access=access,
            command=command,
            ttl_seconds=ttl_seconds,
            node=node,
        )
        session = EndloomSeatSession(
            self.client,
            env_name,
            seat["id"],
            node=node,
            command=command or f"endloom:{(node + '/') if node else ''}{env_name}/{seat['id']}",
            seat_info=seat,
            destroy_on_close=False,
        )
        session.start()
        return session

    def list_peers(self) -> list[dict[str, Any]]:
        return self.client.peers()


def get_terminal_backend(*, preferred: Optional[str] = None,
                         endloom_client: Optional[EndloomClient] = None) -> TerminalBackend:
    """Resolve the active terminal backend without altering default legacy behavior."""
    mode = (preferred or os.environ.get("LAINTAS_TERMINAL_BACKEND") or "legacy").strip().lower()
    if mode == "endloom":
        return EndloomTerminalBackend(endloom_client)
    return LegacyTerminalBackend()
