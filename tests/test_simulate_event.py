"""Check scenario generation and the exclusive end of an appended UTC batch."""

import re
from pathlib import Path

import pandas as pd

from data.generate_data import FAILURE_REASONS, generate_transactions
from data.simulate_event import main, simulate_event


def test_scenario_changes_are_targeted_and_reproducible() -> None:
    start = pd.Timestamp("2026-10-31T00:00:00Z")
    duration = pd.Timedelta(hours=2)
    args = (start, start + duration, "northern_europe", "card", 12_000, 42)
    normal = simulate_event("normal", *args)
    historical = generate_transactions(start, start + duration, 100, 42)
    assert normal.dtypes.equals(historical.dtypes)
    assert normal["transaction_id"].is_unique
    pd.testing.assert_frame_equal(normal, simulate_event("normal", *args))

    target = (normal["region"] == "northern_europe") & (normal["channel"] == "card")
    early = target & (normal["event_timestamp"] < start + duration * 0.30)
    late = target & (normal["event_timestamp"] >= start + duration * 0.75)
    seen_ids = set(historical["transaction_id"]) | set(normal["transaction_id"])

    for scenario in ("degradation", "recovery"):
        batch = simulate_event(scenario, *args)
        assert batch["transaction_id"].is_unique
        assert seen_ids.isdisjoint(batch["transaction_id"])
        seen_ids.update(batch["transaction_id"])
        # Failure reasons are sampled after failures, so their draws can shift.
        comparable = normal.columns.drop(["transaction_id", "failure_reason"])
        pd.testing.assert_frame_equal(
            batch.loc[~target, comparable], normal.loc[~target, comparable]
        )
        assert batch.loc[~batch["is_failed"], "failure_reason"].isna().all()
        assert (
            batch.loc[batch["is_failed"], "failure_reason"].isin(FAILURE_REASONS).all()
        )
        if scenario == "degradation":
            assert batch.loc[early, "is_failed"].equals(normal.loc[early, "is_failed"])
            assert (
                batch.loc[early, "latency_ms"].mean()
                > normal.loc[early, "latency_ms"].mean()
            )
            assert (
                batch.loc[late, "is_failed"].mean()
                > batch.loc[early, "is_failed"].mean()
            )
        else:
            for column in ("latency_ms", "is_failed"):
                assert batch.loc[early, column].mean() > batch.loc[late, column].mean()


def test_cli_writes_parquet_and_reports_exclusive_end(tmp_path: Path, capsys) -> None:
    main(
        ["--scenario", "normal", "--start", "2026-10-31T00:00:00Z"], output_dir=tmp_path
    )
    (path,) = tmp_path.glob("transactions_normal_*.parquet")
    batch = pd.read_parquet(path)
    assert len(batch) == 3000
    assert (
        batch["event_timestamp"]
        .between(
            pd.Timestamp("2026-10-31T00:00:00Z"),
            pd.Timestamp("2026-10-31T02:00:00Z"),
            inclusive="left",
        )
        .all()
    )
    assert re.fullmatch(
        r"txn_20261031T000000Z_[0-9a-f]{8}_000000", batch["transaction_id"].iat[0]
    )
    output = capsys.readouterr().out
    assert "3,000 transactions" in output
    assert "northern_europe/card" in output
    assert "Observed failure rate" in output
    assert "OPS_AS_OF=2026-10-31T02:00:00+00:00" in output
