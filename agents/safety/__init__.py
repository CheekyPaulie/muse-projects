"""Safety Agent — screens a token, returns SAFE / WATCH / AVOID.

Lazy import (PEP 562) so `python -m agents.safety.agent` does not
double-import the module and warn.
"""

__all__ = ["SafetyReport", "screen_token"]


def __getattr__(name):
    if name in __all__:
        from agents.safety import agent as _agent

        return getattr(_agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
