"""Synthetic payment transaction generator for Ops Intelligence Agent."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv

DEFAULT_START = "2026-10-01T00:00:00Z"
DEFAULT_END = "2026-10-31T00:00:00Z"
DEFAULT_SEED = 42
DEFAULT_TRANSACTION_COUNT = 400_000
DEFAULT_OUTPUT_DIR = Path("data/generated")

REGIONS: tuple[str, ...] = (
    "northern_europe",
    "western_europe",
    "southern_europe",
)
CHANNELS: tuple[str, ...] = (
    "card",
    "bank_transfer",
    "digital_wallet",
)
MERCHANTS: tuple[str, ...] = tuple(f"merchant_{i:03d}" for i in range(1, 21))
FAILURE_REASONS: tuple[str, ...] = (
    "timeout",
    "provider_error",
    "declined",
    "network_error",
)

# Segment baseline parameters: (failure_prob, median_latency_ms, median_amount, traffic_weight)
_SEGMENT_CONFIG: dict[tuple[str, str], tuple[float, float, float, float]] = {
    ("northern_europe", "card"): (0.012, 115.0, 48.0, 0.13),
    ("northern_europe", "bank_transfer"): (0.010, 185.0, 160.0, 0.08),
    ("northern_europe", "digital_wallet"): (0.013, 95.0, 36.0, 0.10),
    ("western_europe", "card"): (0.014, 120.0, 54.0, 0.16),
    ("western_europe", "bank_transfer"): (0.011, 195.0, 175.0, 0.10),
    ("western_europe", "digital_wallet"): (0.015, 100.0, 40.0, 0.12),
    ("southern_europe", "card"): (0.018, 135.0, 45.0, 0.13),
    ("southern_europe", "bank_transfer"): (0.016, 215.0, 140.0, 0.08),
    ("southern_europe", "digital_wallet"): (0.017, 110.0, 32.0, 0.10),
}

# Proportional event schedule across [start, end):
# (event_type, region, channel, start_frac, end_frac, peak_latency_mult, peak_fail_prob, desc)
_EVENT_TEMPLATES: tuple[tuple[str, str, str, float, float, float, float, str], ...] = (
    (
        "gradual_degradation",
        "western_europe",
        "card",
        0.050,
        0.080,
        3.1,
        0.22,
        "Gradual card processor degradation in Western Europe",
    ),
    (
        "failure_spike",
        "southern_europe",
        "digital_wallet",
        0.120,
        0.135,
        1.9,
        0.28,
        "Sudden digital wallet gateway failure spike in Southern Europe",
    ),
    (
        "recovery",
        "southern_europe",
        "digital_wallet",
        0.135,
        0.155,
        1.9,
        0.22,
        "Progressive recovery following Southern Europe digital wallet spike",
    ),
    (
        "latency_only",
        "northern_europe",
        "bank_transfer",
        0.220,
        0.245,
        2.8,
        0.014,
        "Elevated bank transfer settlement latency without severe failures",
    ),
    (
        "gradual_degradation",
        "southern_europe",
        "card",
        0.340,
        0.370,
        3.2,
        0.25,
        "Gradual card acquiring degradation in Southern Europe",
    ),
    (
        "failure_spike",
        "western_europe",
        "bank_transfer",
        0.450,
        0.465,
        1.7,
        0.24,
        "Sudden bank transfer clearing spike in Western Europe",
    ),
    (
        "recovery",
        "western_europe",
        "bank_transfer",
        0.465,
        0.485,
        1.7,
        0.20,
        "Progressive recovery for Western Europe bank transfers",
    ),
    (
        "gradual_degradation",
        "northern_europe",
        "digital_wallet",
        0.630,
        0.655,
        2.9,
        0.24,
        "Gradual digital wallet degradation in Northern Europe (validation window)",
    ),
    (
        "latency_only",
        "western_europe",
        "digital_wallet",
        0.710,
        0.730,
        3.0,
        0.016,
        "Latency-only degradation in Western Europe digital wallets",
    ),
    (
        "failure_spike",
        "southern_europe",
        "bank_transfer",
        0.750,
        0.765,
        2.0,
        0.26,
        "Sudden bank transfer failure spike in Southern Europe",
    ),
    (
        "recovery",
        "southern_europe",
        "bank_transfer",
        0.765,
        0.785,
        2.0,
        0.21,
        "Progressive recovery for Southern Europe bank transfers",
    ),
    (
        "latency_only",
        "southern_europe",
        "card",
        0.830,
        0.850,
        2.6,
        0.020,
        "Latency-only card slowdown in Southern Europe (test window)",
    ),
    (
        "failure_spike",
        "western_europe",
        "card",
        0.860,
        0.875,
        2.1,
        0.27,
        "Sudden card failure spike in Western Europe (test window)",
    ),
    (
        "gradual_degradation",
        "northern_europe",
        "card",
        0.965,
        1.000,
        3.4,
        0.24,
        "Gradual card payment degradation in Northern Europe towards period end",
    ),
)

_REASON_WEIGHTS_NORMAL = np.array([0.25, 0.25, 0.35, 0.15])
_REASON_WEIGHTS_LATENCY = np.array([0.50, 0.20, 0.10, 0.20])
_REASON_WEIGHTS_FAILURE = np.array([0.30, 0.45, 0.10, 0.15])


@dataclass(frozen=True)
class AnomalyWindow:
    """Lightweight representation of a synthetic degradation or recovery window."""

    event_id: str
    event_type: str
    region: str
    channel: str
    start_timestamp: pd.Timestamp
    end_timestamp: pd.Timestamp
    peak_latency_multiplier: float
    peak_failure_probability: float
    description: str

    def to_dict(self) -> dict[str, object]:
        """Serialize window metadata into JSON-compatible primitives."""
        payload = asdict(self)
        payload["start_timestamp"] = self.start_timestamp.isoformat()
        payload["end_timestamp"] = self.end_timestamp.isoformat()
        return payload


def _parse_utc_timestamp(value: str | datetime | pd.Timestamp) -> pd.Timestamp:
    """Parse a timestamp value into a timezone-aware UTC pandas Timestamp."""
    ts = pd.Timestamp(value)
    if pd.isna(ts):
        raise ValueError(f"Invalid timestamp: {value!r}")
    if ts.tzinfo is None:
        return ts.tz_localize("UTC")
    return ts.tz_convert("UTC")


def _validate_non_overlapping(windows: list[AnomalyWindow]) -> None:
    """Ensure no two anomaly windows overlap within the same region and channel."""
    by_segment: dict[tuple[str, str], list[AnomalyWindow]] = {}
    for window in windows:
        by_segment.setdefault((window.region, window.channel), []).append(window)

    for segment, seg_windows in by_segment.items():
        ordered = sorted(seg_windows, key=lambda w: w.start_timestamp)
        for prev, curr in itertools.pairwise(ordered):
            if prev.end_timestamp > curr.start_timestamp:
                raise ValueError(
                    f"Overlapping events in {segment}: {prev.event_id} and {curr.event_id}"
                )


def generate_anomaly_schedule(
    start: str | datetime | pd.Timestamp = DEFAULT_START,
    end: str | datetime | pd.Timestamp = DEFAULT_END,
) -> list[AnomalyWindow]:
    """Build a deterministic, non-overlapping schedule of synthetic anomaly windows."""
    start_ts = _parse_utc_timestamp(start)
    end_ts = _parse_utc_timestamp(end)
    if end_ts <= start_ts:
        raise ValueError("End timestamp must be strictly after start timestamp.")

    total_duration = end_ts - start_ts
    windows: list[AnomalyWindow] = []
    for idx, template in enumerate(_EVENT_TEMPLATES, start=1):
        (
            event_type,
            region,
            channel,
            start_frac,
            end_frac,
            peak_lat_mult,
            peak_fail_prob,
            description,
        ) = template
        event_start = (start_ts + total_duration * start_frac).floor("s")
        event_end = (start_ts + total_duration * end_frac).floor("s")
        if event_end <= event_start:
            continue
        windows.append(
            AnomalyWindow(
                event_id=f"evt_{idx:03d}",
                event_type=event_type,
                region=region,
                channel=channel,
                start_timestamp=event_start,
                end_timestamp=event_end,
                peak_latency_multiplier=peak_lat_mult,
                peak_failure_probability=peak_fail_prob,
                description=description,
            )
        )

    _validate_non_overlapping(windows)
    return windows


def _apply_anomaly_effects(
    timestamps_us: np.ndarray,
    regions: np.ndarray,
    channels: np.ndarray,
    latency_mult: np.ndarray,
    fail_prob: np.ndarray,
    reason_mode: np.ndarray,
    windows: list[AnomalyWindow],
) -> None:
    """Apply synthetic degradation and recovery adjustments in place."""
    for window in windows:
        start_us = window.start_timestamp.floor("us").value // 1_000
        end_us = window.end_timestamp.floor("us").value // 1_000
        mask = (
            (regions == window.region)
            & (channels == window.channel)
            & (timestamps_us >= start_us)
            & (timestamps_us < end_us)
        )
        if not np.any(mask):
            continue

        progress = (timestamps_us[mask] - start_us) / float(end_us - start_us)
        base_prob = fail_prob[mask]

        if window.event_type == "gradual_degradation":
            lat_factor = np.clip(progress / 0.55, 0.0, 1.0)
            fail_factor = np.clip((progress - 0.35) / 0.55, 0.0, 1.0)
            latency_mult[mask] = (
                1.0 + (window.peak_latency_multiplier - 1.0) * lat_factor
            )
            fail_prob[mask] = (
                base_prob + (window.peak_failure_probability - base_prob) * fail_factor
            )
            reason_mode[mask] = 1
        elif window.event_type == "failure_spike":
            latency_mult[mask] = window.peak_latency_multiplier
            fail_prob[mask] = np.maximum(base_prob, window.peak_failure_probability)
            reason_mode[mask] = 2
        elif window.event_type == "recovery":
            remaining = 1.0 - progress
            latency_mult[mask] = (
                1.0 + (window.peak_latency_multiplier - 1.0) * remaining
            )
            fail_prob[mask] = (
                base_prob + (window.peak_failure_probability - base_prob) * remaining
            )
            reason_mode[mask] = 2
        elif window.event_type == "latency_only":
            bell = np.sin(np.pi * progress)
            latency_mult[mask] = 1.0 + (window.peak_latency_multiplier - 1.0) * bell
            fail_prob[mask] = np.maximum(
                base_prob, window.peak_failure_probability * 0.5 + base_prob * 0.5
            )
            reason_mode[mask] = 1


def _sample_failure_reasons(
    rng: np.random.Generator,
    is_failed: np.ndarray,
    reason_mode: np.ndarray,
) -> pd.Series:
    """Sample failure reasons for failed transactions and leave successes null."""
    reasons = np.full(is_failed.shape[0], None, dtype=object)
    weights_by_mode = {
        0: _REASON_WEIGHTS_NORMAL,
        1: _REASON_WEIGHTS_LATENCY,
        2: _REASON_WEIGHTS_FAILURE,
    }
    for mode, weights in weights_by_mode.items():
        idx = np.flatnonzero(is_failed & (reason_mode == mode))
        if idx.size > 0:
            reasons[idx] = rng.choice(FAILURE_REASONS, size=idx.size, p=weights)

    return pd.Series(reasons, dtype="string")


def generate_transactions(
    start: str | datetime | pd.Timestamp = DEFAULT_START,
    end: str | datetime | pd.Timestamp = DEFAULT_END,
    transaction_count: int = DEFAULT_TRANSACTION_COUNT,
    seed: int = DEFAULT_SEED,
    *,
    windows: list[AnomalyWindow] | None = None,
    batch_key: str | None = None,
) -> pd.DataFrame:
    """Generate a reproducible synthetic payment transactions DataFrame."""
    start_ts = _parse_utc_timestamp(start)
    end_ts = _parse_utc_timestamp(end)
    if end_ts <= start_ts:
        raise ValueError("End timestamp must be strictly after start timestamp.")
    if transaction_count <= 0:
        raise ValueError("transaction_count must be positive.")

    rng = np.random.default_rng(seed)

    start_us = start_ts.ceil("us").value // 1_000
    end_us = end_ts.ceil("us").value // 1_000
    timestamps_us = rng.integers(
        start_us, end_us, size=transaction_count, dtype=np.int64
    )
    timestamps_us.sort()

    segments = list(_SEGMENT_CONFIG.keys())
    seg_weights = np.array(
        [_SEGMENT_CONFIG[seg][3] for seg in segments], dtype=np.float64
    )
    seg_weights /= seg_weights.sum()

    seg_indices = rng.choice(len(segments), size=transaction_count, p=seg_weights)
    regions_arr = np.array([segments[i][0] for i in seg_indices], dtype=object)
    channels_arr = np.array([segments[i][1] for i in seg_indices], dtype=object)

    merchant_indices = rng.integers(0, len(MERCHANTS), size=transaction_count)
    merchants_arr = np.array(MERCHANTS, dtype=object)[merchant_indices]

    merchant_amount_mult = rng.uniform(0.85, 1.20, size=len(MERCHANTS))[
        merchant_indices
    ]
    merchant_latency_mult = rng.uniform(0.90, 1.10, size=len(MERCHANTS))[
        merchant_indices
    ]

    base_fail_prob = np.array(
        [_SEGMENT_CONFIG[segments[i]][0] for i in seg_indices], dtype=np.float64
    )
    base_latency = np.array(
        [_SEGMENT_CONFIG[segments[i]][1] for i in seg_indices], dtype=np.float64
    )
    base_amount = np.array(
        [_SEGMENT_CONFIG[segments[i]][2] for i in seg_indices], dtype=np.float64
    )

    latency_mult = np.ones(transaction_count, dtype=np.float64)
    fail_prob = base_fail_prob.copy()
    # 0 = normal baseline, 1 = latency/gradual bias, 2 = failure spike/recovery bias
    reason_mode = np.zeros(transaction_count, dtype=np.int8)

    if windows is None:
        windows = generate_anomaly_schedule(start_ts, end_ts)
    _apply_anomaly_effects(
        timestamps_us=timestamps_us,
        regions=regions_arr,
        channels=channels_arr,
        latency_mult=latency_mult,
        fail_prob=fail_prob,
        reason_mode=reason_mode,
        windows=windows,
    )

    fail_prob = np.clip(fail_prob, 0.0, 0.99)
    is_failed = rng.random(transaction_count) < fail_prob

    latency_noise = rng.lognormal(mean=0.0, sigma=0.28, size=transaction_count)
    latency_ms = np.maximum(
        np.rint(
            base_latency * latency_mult * merchant_latency_mult * latency_noise
        ).astype(np.int64),
        1,
    )

    amount_noise = rng.lognormal(mean=0.0, sigma=0.65, size=transaction_count)
    amount = np.maximum(
        np.round(base_amount * merchant_amount_mult * amount_noise, 2),
        0.01,
    )

    failure_reason = _sample_failure_reasons(rng, is_failed, reason_mode)

    identity = f"{start_ts.isoformat()}|{end_ts.isoformat()}"
    if batch_key is not None:
        identity = f"{identity}|{batch_key}|{seed}|{transaction_count}"
    window_digest = hashlib.sha256(identity.encode()).hexdigest()[:8]
    id_prefix = f"txn_{start_ts.strftime('%Y%m%dT%H%M%SZ')}_{window_digest}"
    width = max(6, len(str(transaction_count)))
    transaction_ids = [f"{id_prefix}_{i:0{width}d}" for i in range(transaction_count)]

    event_timestamps = pd.to_datetime(timestamps_us, unit="us", utc=True)

    return pd.DataFrame(
        {
            "transaction_id": pd.Series(transaction_ids, dtype="string"),
            "event_timestamp": event_timestamps,
            "merchant_id": pd.Series(merchants_arr, dtype="string"),
            "region": pd.Series(regions_arr, dtype="string"),
            "channel": pd.Series(channels_arr, dtype="string"),
            "amount": pd.Series(amount, dtype="float64"),
            "latency_ms": pd.Series(latency_ms, dtype="int64"),
            "is_failed": pd.Series(is_failed, dtype="bool"),
            "failure_reason": failure_reason,
        }
    )


def save_dataset(
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    start: str | datetime | pd.Timestamp = DEFAULT_START,
    end: str | datetime | pd.Timestamp = DEFAULT_END,
    transaction_count: int = DEFAULT_TRANSACTION_COUNT,
    seed: int = DEFAULT_SEED,
) -> tuple[Path, Path, pd.DataFrame, list[AnomalyWindow]]:
    """Generate transactions and persist both Parquet data and the anomaly manifest."""
    output_dir.mkdir(parents=True, exist_ok=True)
    df = generate_transactions(
        start=start,
        end=end,
        transaction_count=transaction_count,
        seed=seed,
    )
    windows = generate_anomaly_schedule(start=start, end=end)

    parquet_path = output_dir / "transactions.parquet"
    manifest_path = output_dir / "anomaly_manifest.json"

    df.to_parquet(parquet_path, index=False)
    manifest_payload = {
        "start": _parse_utc_timestamp(start).isoformat(),
        "end": _parse_utc_timestamp(end).isoformat(),
        "seed": seed,
        "transaction_count": len(df),
        "events": [window.to_dict() for window in windows],
    }
    manifest_path.write_text(json.dumps(manifest_payload, indent=2), encoding="utf-8")

    return parquet_path, manifest_path, df, windows


def main() -> None:
    """CLI entry point configured via environment variables."""
    load_dotenv()

    start = os.getenv("DATA_START", DEFAULT_START)
    end = os.getenv("DATA_END", DEFAULT_END)
    seed = int(os.getenv("DATA_SEED", str(DEFAULT_SEED)))
    transaction_count = int(
        os.getenv("DATA_TRANSACTION_COUNT", str(DEFAULT_TRANSACTION_COUNT))
    )

    parquet_path, manifest_path, df, windows = save_dataset(
        output_dir=DEFAULT_OUTPUT_DIR,
        start=start,
        end=end,
        transaction_count=transaction_count,
        seed=seed,
    )

    failure_rate = float(df["is_failed"].mean()) * 100.0
    print(
        f"Generated {len(df):,} transactions "
        f"[{_parse_utc_timestamp(start).isoformat()} -> {_parse_utc_timestamp(end).isoformat()}) | "
        f"failure_rate={failure_rate:.2f}% | events={len(windows)} | "
        f"parquet={parquet_path} | manifest={manifest_path}"
    )


if __name__ == "__main__":
    main()
