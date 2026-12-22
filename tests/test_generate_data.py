"""Check deterministic synthetic payments and the scheduled degradation scenarios."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pandas as pd
import pytest

from data.generate_data import (
    CHANNELS,
    FAILURE_REASONS,
    MERCHANTS,
    REGIONS,
    generate_anomaly_schedule,
    generate_transactions,
    save_dataset,
)

EXPECTED_COLUMNS = [
    "transaction_id",
    "event_timestamp",
    "merchant_id",
    "region",
    "channel",
    "amount",
    "latency_ms",
    "is_failed",
    "failure_reason",
]


def test_reproducibility_same_seed_and_parameters() -> None:
    df_a = generate_transactions(
        start="2026-10-01T00:00:00Z",
        end="2026-10-03T00:00:00Z",
        transaction_count=1000,
        seed=123,
    )
    df_b = generate_transactions(
        start="2026-10-01T00:00:00Z",
        end="2026-10-03T00:00:00Z",
        transaction_count=1000,
        seed=123,
    )
    pd.testing.assert_frame_equal(df_a, df_b)


def test_schema_dtypes_and_row_count() -> None:
    df = generate_transactions(
        start="2026-10-01T00:00:00Z",
        end="2026-10-02T00:00:00Z",
        transaction_count=500,
        seed=42,
    )
    assert list(df.columns) == EXPECTED_COLUMNS
    assert len(df) == 500
    assert pd.api.types.is_string_dtype(df["transaction_id"])
    assert isinstance(df["event_timestamp"].dtype, pd.DatetimeTZDtype)
    assert str(df["event_timestamp"].dtype.tz) == "UTC"
    assert pd.api.types.is_string_dtype(df["merchant_id"])
    assert pd.api.types.is_string_dtype(df["region"])
    assert pd.api.types.is_string_dtype(df["channel"])
    assert pd.api.types.is_float_dtype(df["amount"])
    assert pd.api.types.is_integer_dtype(df["latency_ms"])
    assert pd.api.types.is_bool_dtype(df["is_failed"])
    assert pd.api.types.is_string_dtype(df["failure_reason"])


def test_unique_transaction_ids_across_non_overlapping_windows() -> None:
    df_1 = generate_transactions(
        start="2026-10-01T00:00:00Z",
        end="2026-10-02T00:00:00Z",
        transaction_count=400,
        seed=42,
    )
    df_2 = generate_transactions(
        start="2026-10-02T00:00:00Z",
        end="2026-10-03T00:00:00Z",
        transaction_count=400,
        seed=42,
    )
    assert df_1["transaction_id"].is_unique
    assert df_2["transaction_id"].is_unique
    assert set(df_1["transaction_id"]).isdisjoint(set(df_2["transaction_id"]))


def test_timestamps_within_half_open_utc_interval() -> None:
    start = pd.Timestamp("2026-10-10T00:00:00Z")
    end = pd.Timestamp("2026-10-12T00:00:00Z")
    df = generate_transactions(start=start, end=end, transaction_count=1000, seed=7)

    assert (df["event_timestamp"] >= start).all()
    assert (df["event_timestamp"] < end).all()
    assert df["event_timestamp"].is_monotonic_increasing


def test_positive_amounts_and_latency() -> None:
    df = generate_transactions(
        start="2026-10-01T00:00:00Z",
        end="2026-10-02T00:00:00Z",
        transaction_count=1000,
        seed=42,
    )
    assert (df["amount"] > 0).all()
    assert (df["amount"] == df["amount"].round(2)).all()
    assert (df["latency_ms"] > 0).all()


def test_valid_categorical_values_and_null_failure_reasons() -> None:
    df = generate_transactions(
        start="2026-10-01T00:00:00Z",
        end="2026-10-15T00:00:00Z",
        transaction_count=3000,
        seed=42,
    )
    assert set(df["region"].unique()).issubset(set(REGIONS))
    assert set(df["channel"].unique()).issubset(set(CHANNELS))
    assert set(df["merchant_id"].unique()).issubset(set(MERCHANTS))

    succeeded = df[~df["is_failed"]]
    failed = df[df["is_failed"]]
    assert not succeeded.empty
    assert not failed.empty
    assert succeeded["failure_reason"].isna().all()
    assert failed["failure_reason"].notna().all()
    assert set(failed["failure_reason"].unique()).issubset(set(FAILURE_REASONS))


def test_gradual_degradation_event_increases_latency_and_failures() -> None:
    start = "2026-10-01T00:00:00Z"
    end = "2026-10-31T00:00:00Z"
    df = generate_transactions(
        start=start,
        end=end,
        transaction_count=20_000,
        seed=42,
    )
    windows = generate_anomaly_schedule(start=start, end=end)
    ne_card_late = [
        w
        for w in windows
        if w.region == "northern_europe"
        and w.channel == "card"
        and w.event_type == "gradual_degradation"
    ]
    assert len(ne_card_late) == 1
    event = ne_card_late[0]

    ne_card = df[(df["region"] == "northern_europe") & (df["channel"] == "card")]
    in_event = ne_card[
        (ne_card["event_timestamp"] >= event.start_timestamp)
        & (ne_card["event_timestamp"] < event.end_timestamp)
    ]
    baseline = ne_card[ne_card["event_timestamp"] < event.start_timestamp]

    assert not in_event.empty
    assert not baseline.empty
    assert in_event["latency_ms"].mean() > baseline["latency_ms"].mean() * 1.5
    assert in_event["is_failed"].mean() > baseline["is_failed"].mean() * 3.0

    # Verify latency rises in the early precursor phase before failures escalate.
    duration = event.end_timestamp - event.start_timestamp
    early_phase = in_event[
        in_event["event_timestamp"] < event.start_timestamp + duration * 0.35
    ]
    late_phase = in_event[
        in_event["event_timestamp"] >= event.start_timestamp + duration * 0.65
    ]
    assert not early_phase.empty
    assert not late_phase.empty
    assert early_phase["latency_ms"].mean() > baseline["latency_ms"].mean() * 1.2
    assert late_phase["is_failed"].mean() > early_phase["is_failed"].mean() * 2.0


def test_anomaly_schedule_has_no_segment_overlaps_and_covers_types() -> None:
    windows = generate_anomaly_schedule(
        start="2026-10-01T00:00:00Z",
        end="2026-10-31T00:00:00Z",
    )
    event_types = {w.event_type for w in windows}
    assert event_types == {
        "gradual_degradation",
        "failure_spike",
        "recovery",
        "latency_only",
    }

    by_segment: dict[tuple[str, str], list[tuple[pd.Timestamp, pd.Timestamp]]] = {}
    for w in windows:
        by_segment.setdefault((w.region, w.channel), []).append(
            (w.start_timestamp, w.end_timestamp)
        )
    for intervals in by_segment.values():
        intervals.sort()
        for (_, prev_end), (curr_start, _) in itertools.pairwise(intervals):
            assert prev_end <= curr_start


def test_save_dataset_writes_parquet_and_manifest(tmp_path: Path) -> None:
    parquet_path, manifest_path, df, windows = save_dataset(
        output_dir=tmp_path,
        start="2026-10-01T00:00:00Z",
        end="2026-10-05T00:00:00Z",
        transaction_count=800,
        seed=42,
    )
    assert parquet_path.exists()
    assert manifest_path.exists()

    loaded = pd.read_parquet(parquet_path)
    assert list(loaded.columns) == EXPECTED_COLUMNS
    assert len(loaded) == len(df) == 800

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["transaction_count"] == 800
    assert len(manifest["events"]) == len(windows)


@pytest.mark.parametrize(
    ("start", "end", "count"),
    [
        ("2026-10-02T00:00:00Z", "2026-10-01T00:00:00Z", 100),
        ("2026-10-01T00:00:00Z", "2026-10-01T00:00:00Z", 100),
        ("2026-10-01T00:00:00Z", "2026-10-02T00:00:00Z", 0),
    ],
)
def test_invalid_inputs_raise_value_error(start: str, end: str, count: int) -> None:
    with pytest.raises(ValueError):
        generate_transactions(start=start, end=end, transaction_count=count, seed=42)
