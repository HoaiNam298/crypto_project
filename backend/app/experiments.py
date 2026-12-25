"""T14: pin a historical dataset and protocol without computing strategy performance."""

import argparse
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.config import ROOT
from app.decisions.versions import digest, manifests
from app.domain.analysis import WINDOW
from app.market.contexts import INTERVAL_MS
from app.market.normalize import normalize_candle, timestamp
from app.market.provider import BinanceRest, ProviderError

DEFAULT_CONFIG = ROOT / "backend/experiments/dataset_v1.json"
SOURCE_DOC = (
    "https://developers.binance.com/en/docs/catalog/"
    "core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data"
)


class Split(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: Literal["development", "validation", "final_test"]
    start: datetime
    end: datetime

    @model_validator(mode="after")
    def check_bounds(self):
        for value in (self.start, self.end):
            if (
                value.utcoffset() != timedelta(0)
                or value.minute
                or value.second
                or value.microsecond
            ):
                raise ValueError("UTC_HOUR_ALIGNED_BOUNDARY_REQUIRED")
        if self.start >= self.end:
            raise ValueError("EMPTY_SPLIT")
        return self


class DatasetPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1]
    dataset_id: str = Field(pattern=r"^[A-Z0-9_]{1,80}$")
    approval: Literal["USER_APPROVED_2026-12-24"]
    timezone: Literal["UTC"]
    symbols: tuple[Literal["BTCUSDT"], Literal["ETHUSDT"]]
    intervals: tuple[Literal["15m"], Literal["1h"]]
    splits: tuple[Split, Split, Split]

    @model_validator(mode="after")
    def check_splits(self):
        if [s.name for s in self.splits] != ["development", "validation", "final_test"]:
            raise ValueError("CHRONOLOGICAL_SPLITS_REQUIRED")
        if any(a.end != b.start for a, b in zip(self.splits, self.splits[1:])):
            raise ValueError("CONTIGUOUS_NONOVERLAPPING_SPLITS_REQUIRED")
        return self


def load_plan(path=DEFAULT_CONFIG):
    return DatasetPlan.model_validate_json(Path(path).read_text(encoding="utf8"))


def context_bounds(plan, interval):
    step = timedelta(milliseconds=INTERVAL_MS[interval])
    # 250 reference inputs include the reference candle; hourly context needs its own 250.
    return plan.splits[0].start - WINDOW * step, plan.splits[-1].end


def reference_split(plan, as_of, interval):
    """A reference is scored only if its full one-bar target remains in that split."""
    if as_of.utcoffset() != timedelta(0):
        raise ValueError("UTC_REFERENCE_REQUIRED")
    step_ms = INTERVAL_MS[interval]
    if as_of.microsecond or int(as_of.timestamp() * 1000) % step_ms:
        raise ValueError("NATIVE_INTERVAL_BOUNDARY_REQUIRED")
    target_at = as_of + timedelta(milliseconds=step_ms)
    return next((s.name for s in plan.splits if s.start <= as_of < target_at <= s.end), None)


def code_version():
    files = [
        "app/experiments.py",
        "app/decisions/versions.py",
        "app/domain/analysis.py",
        "app/domain/evaluation.py",
        "app/market/contexts.py",
        "app/market/normalize.py",
        "app/market/provider.py",
    ]
    hashes = {
        name: hashlib.sha256(
            (ROOT / "backend" / name).read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for name in files
    }
    return dict(digest=digest(hashes), files=hashes)


def protocol_manifest(plan):
    versions = {key: dict(kind=kind, manifest=value) for key, (kind, value) in manifests().items()}
    ranges = []
    for split in plan.splits:
        for interval in plan.intervals:
            step = timedelta(milliseconds=INTERVAL_MS[interval])
            ranges.append(
                dict(
                    split=split.name,
                    interval=interval,
                    first_reference=split.start.isoformat(),
                    last_reference=(split.end - step).isoformat(),
                    expected_references=int((split.end - split.start) / step),
                    warmup_start=(split.start - WINDOW * step).isoformat(),
                    target_end_inclusive=split.end.isoformat(),
                )
            )
    policy = dict(
        execution_mode="BACKTEST",
        reference="CANDLE_END_START_INCLUSIVE_TARGET_END_INCLUSIVE",
        warmup_bars=WINDOW,
        warmup_scored=False,
        prior_split_history_for_warmup=True,
        hourly_context="SAME_SYMBOL_END_AT_OR_BEFORE_REFERENCE_LAST_250",
        hourly_is_filter=False,
        invalid_data="KEEP_REFERENCE_AND_REASON_NO_FILL_NO_FORWARD_FILL",
        missing_target="INVALID_NOT_PENDING_SIMULATION_HAS_ENDED",
        corrections="PIN_CONTENT_NEW_SOURCE_REVISION_REQUIRES_NEW_DATA_VERSION",
        target_receipt_clock="HISTORICAL_SIMULATION_NOT_LIVE_24H_RECEIPT_DEADLINE",
        comparison="SAME_ELIGIBLE_REFERENCES_TARGETS_DELTA_PLUS_COMMON_DIRECTED_INTERSECTION",
        zero_denominator="NA_WITH_NUMERATOR_DENOMINATOR_AND_SAMPLE_COUNTS",
        exclusions="REPORT_WARMUP_GAP_QUALITY_ZERO_VOLUME_MISSING_TARGET_AND_BOUNDARY",
        final_test="QUALITY_CHECKS_ONLY_UNTIL_T16_NO_METRICS_OR_PARAMETER_SELECTION",
        freeze="T16_PIN_DATA_CONFIG_DOMAIN_RUNNER_EVALUATOR_HASHES_BEFORE_FINAL_TEST",
        post_test_changes="NEW_VERSION_REUSED_HOLDOUT_NO_LONGER_INDEPENDENT",
        evidence_status="EXPERIMENTAL_UNTIL_TRACEABLE_T16_REPORT_NOT_PROOF_OF_PROFIT",
    )
    return dict(
        schema_version=1,
        config=plan.model_dump(mode="json"),
        config_digest=digest(plan.model_dump(mode="json")),
        versions=versions,
        versions_digest=digest(versions),
        code_version=code_version(),
        policy=policy,
        scoring_ranges=ranges,
        freeze_status="NOT_FROZEN_T16_REQUIRED",
        data_version=None,
        status="PROTOCOL_APPROVED_DATA_NOT_MATERIALIZED",
    )


def collect_context(plan, symbol, interval, provider, directory, *, sleeper=time.sleep):
    """Write a new isolated file. Never enqueue LIVE/REPLAY or alter the canonical database."""
    start, end = context_bounds(plan, interval)
    step = INTERVAL_MS[interval]
    cursor, end_ms = int(start.timestamp() * 1000), int(end.timestamp() * 1000)
    start_ms = cursor
    source_ms = provider.server_time()
    if end_ms > source_ms:
        raise ValueError("DATASET_NOT_CLOSED")
    filename = f"{symbol}_{interval}.jsonl"
    count, pages, gaps, previous = 0, 0, 0, start_ms - step
    fingerprint = hashlib.sha256()
    with (directory / filename).open("xb") as output:
        while cursor < end_ms:
            rows = provider.klines(symbol, interval, cursor, end_ms - 1, 499)
            if not isinstance(rows, list) or len(rows) > 499:
                raise ValueError("INVALID_DATASET_PAGE")
            pages += 1
            if not rows:
                break
            for raw in rows:
                value = normalize_candle(raw, 0, source_ms, interval=interval)
                if value is None:
                    raise ValueError("UNCLOSED_DATASET_CANDLE")
                open_ms = int(value["open_time"].timestamp() * 1000)
                if open_ms < cursor or open_ms >= end_ms or open_ms <= previous:
                    raise ValueError("DUPLICATE_UNORDERED_OR_OUT_OF_RANGE_CANDLE")
                gaps += (open_ms - previous) // step - 1
                previous = open_ms
                del value["symbol_id"]
                value["symbol"] = symbol
                line = (
                    json.dumps(value, default=str, sort_keys=True, separators=(",", ":")) + "\n"
                ).encode()
                output.write(line)
                fingerprint.update(line)
                count += 1
            cursor = previous + step
            sleeper(0.25)
        gaps += max(0, (end_ms - previous - step) // step)
    return dict(
        symbol=symbol,
        interval=interval,
        file=filename,
        sha256=fingerprint.hexdigest(),
        candles=count,
        expected_candles=(end_ms - start_ms) // step,
        missing_candles=gaps,
        start=start.isoformat(),
        end_exclusive=end.isoformat(),
        pages=pages,
        source_time=timestamp(source_ms).isoformat(),
    )


def materialize(plan, directory, provider=None, *, sleeper=time.sleep):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    manifest = protocol_manifest(plan)
    manifest["source"] = dict(
        exchange="BINANCE", market="USD_M_FUTURES", endpoint="/fapi/v1/klines", docs=SOURCE_DOC
    )
    manifest["created_at"] = datetime.now(UTC).isoformat()
    manifest["contexts"] = []
    manifest["status"] = "COLLECTING"
    path = directory / "manifest.json"

    def save():
        path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")

    save()
    try:
        for symbol in plan.symbols:
            for interval in plan.intervals:
                result = collect_context(
                    plan, symbol, interval, provider or BinanceRest(), directory, sleeper=sleeper
                )
                manifest["contexts"].append(result)
                save()
                print(f"Collected {symbol}/{interval}: {result['candles']} candles", flush=True)
        hashes = {c["file"]: c["sha256"] for c in manifest["contexts"]}
        manifest["data_version"] = digest(hashes)
        manifest["status"] = (
            "DATA_PINNED_QUALITY_GAPS"
            if any(c["missing_candles"] for c in manifest["contexts"])
            else "DATA_PINNED_QUALITY_OK"
        )
    except Exception:
        manifest["status"] = "COLLECTION_FAILED_NOT_USABLE"
        raise
    finally:
        save()
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output", type=Path, help="Create a new isolated dataset directory")
    args = parser.parse_args()
    try:
        plan = load_plan(args.config)
        result = materialize(plan, args.output) if args.output else protocol_manifest(plan)
        print(json.dumps(result, indent=2))
        return 0
    except (ValueError, OSError, ProviderError):
        print("DATASET_PREPARATION_FAILED: check config, source and a new output directory.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
