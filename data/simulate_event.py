"""Generate a local transaction batch with `python -m data.simulate_event`."""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from data.generate_data import (
    CHANNELS,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_SEED,
    REGIONS,
    AnomalyWindow,
    _parse_utc_timestamp,
    generate_transactions,
)

SCENARIOS = ("normal", "degradation", "recovery")


def simulate_event(
    scenario: str,
    start: pd.Timestamp,
    end: pd.Timestamp,
    region: str,
    channel: str,
    transactions: int,
    seed: int,
) -> pd.DataFrame:
    """Generate a batch with a single targeted event or baseline traffic."""
    windows = []
    if scenario != "normal":
        windows.append(
            AnomalyWindow(
                event_id=f"sim_{scenario}",
                event_type="gradual_degradation"
                if scenario == "degradation"
                else "recovery",
                region=region,
                channel=channel,
                start_timestamp=start.ceil("us"),
                end_timestamp=end.ceil("us"),
                peak_latency_multiplier=3.0,
                peak_failure_probability=0.24,
                description=f"Simulated {scenario}",
            )
        )
    return generate_transactions(
        start,
        end,
        transactions,
        seed,
        windows=windows,
        batch_key=f"simulation|{scenario}|{region}|{channel}",
    )


def main(
    argv: list[str] | None = None, *, output_dir: Path = DEFAULT_OUTPUT_DIR
) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, required=True)
    parser.add_argument("--region", choices=REGIONS, default="northern_europe")
    parser.add_argument("--channel", choices=CHANNELS, default="card")
    parser.add_argument("--start", required=True, help="Start timestamp in UTC")
    parser.add_argument("--hours", type=int, default=2)
    parser.add_argument("--transactions", type=int, default=3000)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)

    if args.hours <= 0 or args.transactions <= 0 or args.seed < 0:
        parser.error(
            "--hours and --transactions must be positive, and --seed must be non-negative"
        )
    try:
        start = _parse_utc_timestamp(args.start)
        end = start + pd.Timedelta(hours=args.hours)
    except (ValueError, OverflowError) as exc:
        parser.error(f"Invalid simulation interval: {exc}")

    batch = simulate_event(
        args.scenario,
        start,
        end,
        args.region,
        args.channel,
        args.transactions,
        args.seed,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    batch_id = batch["transaction_id"].iat[0].rsplit("_", 1)[0].removeprefix("txn_")
    path = output_dir / f"transactions_{args.scenario}_{batch_id}.parquet"
    batch.to_parquet(path, index=False)

    target = batch[
        (batch["region"] == args.region) & (batch["channel"] == args.channel)
    ]
    target_rate = f"{target['is_failed'].mean():.2%}" if len(target) else "n/a"
    print(
        f"Generated {len(batch):,} transactions [{start.isoformat()}, {end.isoformat()})"
    )
    print(
        f"Target segment: {args.region}/{args.channel} ({len(target):,} transactions)"
    )
    print(
        f"Observed failure rate: {batch['is_failed'].mean():.2%} overall, {target_rate} target"
    )
    print(f"Parquet: {path}")
    print(f"OPS_AS_OF={end.isoformat()} (exclusive end)")


if __name__ == "__main__":
    main()
