"""Scout Agent — stub. Real logic built Dec 4 (hackathon)."""

__all__ = ["ScoutReport", "screen_wallet"]


def __getattr__(name):
    if name in __all__:
        from agents.scout import agent as _agent

        return getattr(_agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
