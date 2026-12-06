"""Orchestrator — the gate (built Dec 5, 2026)."""

__all__ = ["decide", "run_request"]


def __getattr__(name):
    if name in __all__:
        from agents.orchestrator import orchestrator as _orch

        return getattr(_orch, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
