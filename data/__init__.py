"""Synthetic payment transaction generation package."""

from importlib import import_module

__all__ = [
    "CHANNELS",
    "DEFAULT_END",
    "DEFAULT_SEED",
    "DEFAULT_START",
    "DEFAULT_TRANSACTION_COUNT",
    "FAILURE_REASONS",
    "MERCHANTS",
    "REGIONS",
    "AnomalyWindow",
    "generate_anomaly_schedule",
    "generate_transactions",
]


def __getattr__(name: str):
    """Load data generation only for callers that use its exports."""
    if name in __all__:
        return getattr(import_module("data.generate_data"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
