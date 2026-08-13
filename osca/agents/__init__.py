"""Agent adapter registry and factory."""

from __future__ import annotations

from typing import Dict, Type

from osca.agents.base import AgentAdapter

_REGISTRY: Dict[str, Type[AgentAdapter]] = {}


def register(name: str, cls: Type[AgentAdapter]) -> None:
    """Register an agent adapter class under a name."""
    _REGISTRY[name] = cls


def get(name: str) -> Type[AgentAdapter]:
    """Look up a registered adapter class by name.

    Raises KeyError if not found.
    """
    if name not in _REGISTRY:
        available = ", ".join(sorted(_REGISTRY)) or "(none)"
        raise KeyError(
            f"Unknown agent adapter '{name}'. Available: {available}"
        )
    return _REGISTRY[name]


def available_agents() -> list[str]:
    """Return sorted list of registered adapter names."""
    return sorted(_REGISTRY)


# Import built-in adapters at the bottom so they self-register.
# This avoids circular imports: claude.py imports from osca.agents
# (this module), but by the time it does, register() is already defined.
from osca.agents import claude as _claude  # noqa: E402, F401
