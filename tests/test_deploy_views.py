"""Check how BigQuery view templates are rendered and installed in dependency order."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from data.deploy_views import (
    DEFAULT_DATASET,
    VIEW_FILES,
    deploy_views,
    load_env_config,
    load_rendered_views,
    main,
    parse_args,
    validate_dataset,
)


@pytest.mark.parametrize("dataset", ["ops_live", "ops_eval_v1"])
def test_validate_dataset_allows_supported_datasets(dataset: str) -> None:
    assert validate_dataset(dataset) == dataset


@pytest.mark.parametrize("dataset", ["ops_stage", "production", ""])
def test_validate_dataset_rejects_unsupported_datasets(dataset: str) -> None:
    with pytest.raises(ValueError, match="Allowed datasets"):
        validate_dataset(dataset)


def test_load_env_config_reads_project_and_location(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("data.deploy_views.load_dotenv", lambda: False)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("BQ_LOCATION", "europe-west1")

    assert load_env_config() == ("demo-project", "europe-west1")


@pytest.mark.parametrize("missing_var", ["GOOGLE_CLOUD_PROJECT", "BQ_LOCATION"])
def test_load_env_config_missing_var_raises(
    monkeypatch: pytest.MonkeyPatch, missing_var: str
) -> None:
    monkeypatch.setattr("data.deploy_views.load_dotenv", lambda: False)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("BQ_LOCATION", "europe-west1")
    monkeypatch.delenv(missing_var, raising=False)

    with pytest.raises(ValueError, match=missing_var):
        load_env_config()


def test_load_rendered_views_substitutes_placeholders_in_dependency_order() -> None:
    rendered = load_rendered_views("demo-project", "ops_eval_v1")

    view_names = [name for name, _ in rendered]
    assert view_names == ["metrics_15min", "daily_metrics", "baseline_metrics"]
    assert view_names.index("daily_metrics") < view_names.index("baseline_metrics")

    for view_name, sql in rendered:
        assert "{project_id}" not in sql
        assert "{dataset_id}" not in sql
        assert f"`demo-project.ops_eval_v1.{view_name}`" in sql


def test_parse_args_defaults_and_dry_run_aliases() -> None:
    default_args = parse_args([])
    assert default_args.dataset == DEFAULT_DATASET
    assert default_args.dry_run is False

    assert parse_args(["--dataset", "ops_eval_v1", "--dry-run"]).dry_run is True
    assert parse_args(["--print-sql"]).dry_run is True


def test_deploy_views_dry_run_skips_bigquery_client(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mock_client_cls = MagicMock()
    monkeypatch.setattr("data.deploy_views.bigquery.Client", mock_client_cls)

    deployed = deploy_views(
        project_id="demo-project",
        location="europe-west1",
        dataset_id="ops_live",
        dry_run=True,
    )

    mock_client_cls.assert_not_called()
    assert deployed == [
        f"demo-project.ops_live.{view_name}" for view_name, _ in VIEW_FILES
    ]
    out = capsys.readouterr().out
    assert "`demo-project.ops_live.metrics_15min`" in out
    assert "`demo-project.ops_live.daily_metrics`" in out
    assert "`demo-project.ops_live.baseline_metrics`" in out


def test_deploy_views_executes_in_order_and_waits(
    capsys: pytest.CaptureFixture[str],
) -> None:
    mock_job = MagicMock()
    mock_client = MagicMock()
    mock_client.query.return_value = mock_job

    deployed = deploy_views(
        project_id="demo-project",
        location="europe-west1",
        dataset_id="ops_eval_v1",
        client=mock_client,
    )

    assert deployed == [
        "demo-project.ops_eval_v1.metrics_15min",
        "demo-project.ops_eval_v1.daily_metrics",
        "demo-project.ops_eval_v1.baseline_metrics",
    ]
    assert mock_client.query.call_count == 3
    assert mock_job.result.call_count == 3
    executed_sql = [call.args[0] for call in mock_client.query.call_args_list]
    assert "`demo-project.ops_eval_v1.metrics_15min`" in executed_sql[0]
    assert "`demo-project.ops_eval_v1.daily_metrics`" in executed_sql[1]
    assert "`demo-project.ops_eval_v1.baseline_metrics`" in executed_sql[2]
    assert all(
        call.kwargs["location"] == "europe-west1"
        for call in mock_client.query.call_args_list
    )

    out = capsys.readouterr().out
    for name in deployed:
        assert name in out


def test_main_print_sql_reads_env_and_prints_without_cloud_call(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("data.deploy_views.load_dotenv", lambda: False)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("BQ_LOCATION", "europe-west1")
    mock_client_cls = MagicMock()
    monkeypatch.setattr("data.deploy_views.bigquery.Client", mock_client_cls)

    main(["--dataset", "ops_eval_v1", "--print-sql"])

    mock_client_cls.assert_not_called()
    out = capsys.readouterr().out
    assert "`demo-project.ops_eval_v1.baseline_metrics`" in out


def test_render_view_sql_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_rendered_views("demo-project", "ops_live", sql_dir=tmp_path)
