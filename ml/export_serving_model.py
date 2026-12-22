"""Export an XGBoost serving copy for positional prediction requests.

Keep the ordered schema alongside the copy and compare predictions before
and after removing the embedded feature names.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import xgboost as xgb


def export_serving_model(source: Path, output: Path, request: Path) -> Path:
    """Save a new copy and verify that the sample request scores identically."""
    schema_json = (source / "feature_schema.json").read_text(encoding="utf-8")
    schema = json.loads(schema_json)
    names = [feature["name"] for feature in schema["features"]]
    model = xgb.Booster(params={"nthread": 1})
    model.load_model(source / "model" / "model.bst")
    if model.feature_names != names or model.num_features() != len(names):
        raise ValueError("Source model feature names do not match feature_schema.json.")

    instances = json.loads(request.read_text(encoding="utf-8"))["instances"]
    values = np.asarray(instances, dtype=np.float32)
    if values.ndim != 2 or not values.shape[0] or values.shape[1] != len(names):
        raise ValueError(
            f"Expected at least one request row with {len(names)} features."
        )
    if not np.isfinite(values).all():
        raise ValueError("Verification request must contain finite values.")
    expected = model.predict(xgb.DMatrix(values, feature_names=names, nthread=1))
    model.feature_names = None

    output.mkdir(parents=True, exist_ok=False)
    model_dir = output / "model"
    model_dir.mkdir()
    model_path = model_dir / "model.bst"
    model.save_model(model_path)
    serving = xgb.Booster(params={"nthread": 1})
    serving.load_model(model_path)
    actual = serving.predict(xgb.DMatrix(values, nthread=1))
    np.testing.assert_array_equal(actual, expected)
    (output / "feature_schema.json").write_text(schema_json, encoding="utf-8")
    print(
        f"Verified {len(values)} prediction(s) match exactly using positional inputs."
    )
    return model_path


def main(argv: Sequence[str] | None = None) -> None:
    """Read the source, output directory, and verification request paths."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--request", type=Path, required=True)
    args = parser.parse_args(argv)
    path = export_serving_model(args.source, args.output, args.request)
    print(f"Serving model: {path}")


if __name__ == "__main__":
    main()
