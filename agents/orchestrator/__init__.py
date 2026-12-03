"""Orchestrator — the gate. Real logic built Dec 5 (hackathon)."""

__all__ = ["decide", "run_request"]


def __getattr__(name):
    if name in __all__:
        from agents.orchestrator import orchestrator as _orch

        return getattr(_orch, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
