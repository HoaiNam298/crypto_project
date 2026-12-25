import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from app.experiments import (
    DatasetPlan,
    collect_context,
    context_bounds,
    load_plan,
    materialize,
    protocol_manifest,
    reference_split,
)


def short_plan():
    value = load_plan().model_dump(mode="json")
    for index, split in enumerate(value["splits"]):
        split["start"] = f"2025-01-01T{index * 3:02}:00:00Z"
        split["end"] = f"2025-01-01T{(index + 1) * 3:02}:00:00Z"
    return DatasetPlan.model_validate(value)


class HistoricalFeed:
    def __init__(self, *, omit=None, duplicate=False):
        self.omit, self.duplicate = omit, duplicate

    def server_time(self):
        return int(datetime(2026, 1, 1, tzinfo=UTC).timestamp() * 1000)

    def klines(self, symbol, interval, start_ms, end_ms, limit):
        step = 3600000 if interval == "1h" else 900000
        rows = [
            [t, "100", "102", "99", "101", "7", t + step - 1, "707"]
            for t in range(start_ms, min(end_ms + 1, start_ms + limit * step), step)
            if t != self.omit
        ]
        return rows[:1] * 2 if self.duplicate else rows


@pytest.mark.parametrize("interval", ["15m", "1h"])
def test_target_boundaries_and_warmup(interval):
    plan = load_plan()
    step = timedelta(minutes=15) if interval == "15m" else timedelta(hours=1)
    for split in plan.splits:
        assert reference_split(plan, split.start, interval) == split.name
        assert reference_split(plan, split.end - step, interval) == split.name
    assert reference_split(plan, plan.splits[0].start - step, interval) is None
    assert reference_split(plan, plan.splits[-1].end, interval) is None
    start, end = context_bounds(plan, interval)
    assert start == plan.splits[0].start - 250 * step
    assert end == plan.splits[-1].end
    manifest = protocol_manifest(plan)
    ranges = [r for r in manifest["scoring_ranges"] if r["interval"] == interval]
    assert sum(r["expected_references"] for r in ranges) == timedelta(days=365) / step
    assert manifest["freeze_status"] == "NOT_FROZEN_T16_REQUIRED"
    assert manifest["data_version"] is None


@pytest.mark.parametrize("change", ["overlap", "gap", "reorder", "timezone", "naive", "partial"])
def test_reject_ambiguous_or_leaking_splits(change):
    config = load_plan().model_dump(mode="json")
    if change in {"overlap", "gap"}:
        config["splits"][1]["start"] = (
            "2025-06-30T00:00:00Z" if change == "overlap" else "2025-07-02T00:00:00Z"
        )
    elif change == "reorder":
        config["splits"].reverse()
    else:
        config["splits"][0]["start"] = {
            "timezone": "2025-01-01T00:00:00+07:00",
            "naive": "2025-01-01T00:00:00",
            "partial": "2025-01-01T00:15:00Z",
        }[change]
    with pytest.raises(ValueError):
        DatasetPlan.model_validate(config)


def test_reference_rejects_preview_time_and_naive_time():
    plan = load_plan()
    with pytest.raises(ValueError, match="NATIVE_INTERVAL"):
        reference_split(plan, datetime(2025, 5, 1, 0, 15, tzinfo=UTC), "1h")
    with pytest.raises(ValueError, match="UTC_REFERENCE"):
        reference_split(plan, datetime(2025, 5, 1), "15m")


def test_content_pinning_is_repeatable_and_cannot_overwrite(tmp_path):
    plan = short_plan()
    a = materialize(plan, tmp_path / "a", HistoricalFeed(), sleeper=lambda _: None)
    b = materialize(plan, tmp_path / "b", HistoricalFeed(), sleeper=lambda _: None)
    assert a["data_version"] == b["data_version"]
    assert a["status"] == "DATA_PINNED_QUALITY_OK"
    assert len(a["contexts"]) == 4
    for context in a["contexts"]:
        content = (tmp_path / "a" / context["file"]).read_bytes()
        assert hashlib.sha256(content).hexdigest() == context["sha256"]
        assert context["candles"] == context["expected_candles"]
        assert context["missing_candles"] == 0
        assert all(json.loads(line)["symbol"] == context["symbol"] for line in content.splitlines())
    with pytest.raises(FileExistsError):
        materialize(plan, tmp_path / "a", HistoricalFeed(), sleeper=lambda _: None)


def test_missing_data_remains_visible_without_fabrication(tmp_path):
    plan = short_plan()
    missing = int(plan.splits[0].start.timestamp() * 1000)
    result = collect_context(
        plan, "ETHUSDT", "1h", HistoricalFeed(omit=missing), tmp_path, sleeper=lambda _: None
    )
    assert result["missing_candles"] == 1
    assert result["candles"] == result["expected_candles"] - 1


def test_duplicate_source_fails_and_leaves_unusable_manifest(tmp_path):
    directory = tmp_path / "bad"
    with pytest.raises(ValueError, match="DUPLICATE"):
        materialize(short_plan(), directory, HistoricalFeed(duplicate=True), sleeper=lambda _: None)
    manifest = json.loads((directory / "manifest.json").read_text())
    assert manifest["status"] == "COLLECTION_FAILED_NOT_USABLE"
    assert manifest["data_version"] is None
