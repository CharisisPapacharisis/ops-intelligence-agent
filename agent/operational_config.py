"""Resolve the agent's operational dataset, clock, and evaluation mode."""

import os

from data.deploy_views import validate_dataset
from ml.predict import required_env


def read_only_enabled() -> bool:
    """Resolve the trusted process-level incident write setting."""
    setting = os.getenv("OPS_READ_ONLY", "0").strip()
    if setting not in {"0", "1"}:
        raise ValueError("OPS_READ_ONLY must be 0 or 1.")
    return setting == "1"


def evaluation_mode_enabled() -> bool:
    """Read the process-level safety switch. Reject ambiguous settings."""
    setting = os.getenv("OPS_EVAL_MODE", "0").strip()
    if setting not in {"0", "1"}:
        raise ValueError("OPS_EVAL_MODE must be 0 or 1.")
    return setting == "1"


def operational_dataset() -> str:
    """Resolve the configured and allowlisted operational data source."""
    return (
        validate_dataset(os.getenv("OPS_EVAL_DATASET", "ops_eval_v1"))
        if evaluation_mode_enabled()
        else validate_dataset(required_env("BQ_DATASET"))
    )


def dataset_and_timestamp(as_of: str | None) -> tuple[str, str]:
    """Default evaluation to frozen data, with an explicit dynamic source override."""
    dataset = operational_dataset()
    clock = "EVAL_AS_OF" if dataset == "ops_eval_v1" else "OPS_AS_OF"
    return dataset, required_env(clock) if as_of is None else as_of
