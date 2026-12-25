"""Local snapshot registration; no data downloads, scoring, or live-table writes."""

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import insert, text
from sqlalchemy.orm import Session

from app.backtests.models import BacktestCandle, BacktestDataset
from app.config import ROOT, Settings
from app.database import make_engine
from app.decisions.versions import digest
from app.experiments import DatasetPlan, context_bounds
from app.market.contexts import INTERVAL_MS
from app.market.normalize import normalize_candle


def import_snapshot(engine, directory, *, expected=None):
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf8"))
    if expected is None:
        expected = json.loads((ROOT / "backend/experiments/dataset_v1.manifest.json").read_text())
    if manifest != expected or manifest["status"] not in {
        "DATA_PINNED_QUALITY_OK",
        "DATA_PINNED_QUALITY_GAPS",
    }:
        raise ValueError("UNAPPROVED_DATASET_MANIFEST")
    plan = DatasetPlan.model_validate(manifest["config"])
    if digest(manifest["config"]) != manifest["config_digest"]:
        raise ValueError("DATASET_CONFIG_HASH_MISMATCH")
    contexts = manifest["contexts"]
    if {(c["symbol"], c["interval"]) for c in contexts} != {
        (s, i) for s in plan.symbols for i in plan.intervals
    } or len(contexts) != 4:
        raise ValueError("DATASET_CONTEXT_MISMATCH")
    hashes = {c["file"]: c["sha256"] for c in contexts}
    if digest(hashes) != manifest["data_version"]:
        raise ValueError("DATASET_CONTENT_VERSION_MISMATCH")
    version = manifest["data_version"]
    with Session(engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(60615004)"))
        existing = session.get(BacktestDataset, version)
        if existing:
            if existing.manifest != manifest or not existing.ready:
                raise ValueError("DATASET_ALREADY_EXISTS_WITH_DIFFERENT_MANIFEST")
            return version
        session.add(BacktestDataset(version=version, manifest=manifest, ready=False))
        session.flush()
        for c in contexts:
            filename = f"{c['symbol']}_{c['interval']}.jsonl"
            if c["file"] != filename:
                raise ValueError("INVALID_DATASET_FILENAME")
            start, end = context_bounds(plan, c["interval"])
            step = INTERVAL_MS[c["interval"]]
            previous = int(start.timestamp() * 1000) - step
            end_ms = int(end.timestamp() * 1000)
            hasher, count, gaps, batch = hashlib.sha256(), 0, 0, []
            with (directory / filename).open("rb") as source:
                for line in source:
                    hasher.update(line)
                    row = json.loads(line)
                    t = int(datetime.fromisoformat(row["open_time"]).timestamp() * 1000)
                    e = int(datetime.fromisoformat(row["end_time"]).timestamp() * 1000)
                    if (
                        row["symbol"] != c["symbol"]
                        or row["interval"] != c["interval"]
                        or not previous < t < end_ms
                    ):
                        raise ValueError("DATASET_CANDLE_IDENTITY_MISMATCH")
                    raw = [
                        t,
                        *(row[k] for k in ("open", "high", "low", "close", "volume")),
                        e - 1,
                        row["quote_volume"],
                    ]
                    normalized = normalize_candle(raw, 0, end_ms, interval=c["interval"])
                    if (
                        normalized is None
                        or normalized["source_hash"] != row["source_hash"]
                        or row["quality"] != "VALID"
                    ):
                        raise ValueError("DATASET_CANDLE_HASH_MISMATCH")
                    gaps += (t - previous) // step - 1
                    previous, count = t, count + 1
                    batch.append(
                        dict(
                            dataset_version=version,
                            symbol=c["symbol"],
                            interval=c["interval"],
                            end_time=normalized["end_time"],
                            data=row,
                        )
                    )
                    if len(batch) == 500:
                        session.execute(insert(BacktestCandle), batch)
                        batch.clear()
            if batch:
                session.execute(insert(BacktestCandle), batch)
            gaps += max(0, (end_ms - previous - step) // step)
            if (
                hasher.hexdigest() != c["sha256"]
                or count != c["candles"]
                or gaps != c["missing_candles"]
                or count + gaps != c["expected_candles"]
            ):
                raise ValueError("DATASET_FILE_HASH_OR_COUNT_MISMATCH")
        session.get(BacktestDataset, version).ready = True
    return version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    engine = make_engine(Settings())
    try:
        print("Registered dataset:", import_snapshot(engine, args.directory))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
