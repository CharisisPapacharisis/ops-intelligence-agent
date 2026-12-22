"""Expose the payment operations agent to ADK Web and the evaluation CLI."""


def __getattr__(name: str):
    """Load the configured agent only when the package's root is requested."""
    if name == "root_agent":
        from .agent import root_agent

        return root_agent
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
