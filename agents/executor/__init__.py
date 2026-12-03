"""Executor Agent — stub. Real logic built Dec 5 (hackathon)."""

__all__ = ["ExecutionResult", "TradePlan", "execute"]


def __getattr__(name):
    if name in __all__:
        from agents.executor import agent as _agent

        return getattr(_agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
