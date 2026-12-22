"""Check that the positional serving export preserves feature order and model scores."""

import json
from pathlib import Path

import numpy as np
import pytest
import xgboost as xgb

from ml.export_serving_model import export_serving_model
from ml.train import save_artifacts


def test_export_preserves_scores_schema_and_original(tmp_path: Path) -> None:
    names = ["first", "second"]
    values = np.array([[0, 0], [1, 0], [2, 1], [3, 1]])
    named = xgb.DMatrix(values, label=[0, 0, 1, 1], feature_names=names, nthread=1)
    model = xgb.train(
        {"objective": "binary:logistic", "nthread": 1}, named, num_boost_round=2
    )
    source = tmp_path / "source"
    original, _, schema = save_artifacts(
        source, model, {"model_version": "v2", "features": names}
    )
    original_bytes = original.read_bytes()
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"instances": values.tolist()}), encoding="utf-8")
    output = tmp_path / "serving"

    unnamed = xgb.DMatrix(values, nthread=1)
    with pytest.raises(ValueError, match="training data did not have"):
        model.predict(unnamed)
    exported = export_serving_model(source, output, request)
    serving = xgb.Booster(params={"nthread": 1})
    serving.load_model(exported)
    assert serving.feature_names is None
    np.testing.assert_array_equal(serving.predict(unnamed), model.predict(named))
    assert (output / schema.name).read_bytes() == schema.read_bytes()
    assert original.read_bytes() == original_bytes
    with pytest.raises(FileExistsError):
        export_serving_model(source, output, request)
