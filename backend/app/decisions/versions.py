import hashlib
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.decisions.models import ActiveStrategy, AnalysisVersion


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def manifests():
    domain = Path(__file__).resolve().parents[1] / "domain" / "analysis.py"
    code_hash = hashlib.sha256(domain.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    algorithm = dict(
        code_hash=code_hash,
        window=250,
        numeric_precision=50,
        rounding="ROUND_HALF_EVEN",
        ema=[20, 50],
        ema_seed="SMA",
        rsi=14,
        rsi_seed="14_CLOSE_CHANGES",
        atr=14,
        atr_seed="14_TR_WITH_PREVIOUS_CLOSE",
        smoothing="WILDER",
        relative_volume=20,
        volume_reference_excluded=True,
        slope="SAME_WINDOW_LAST_TWO",
    )
    evaluation = dict(
        delta="0.001",
        max_live_delay_seconds=30,
        target_wait_hours=24,
        boundary="STRICT_OUTSIDE_FLAT",
        horizon_bars=1,
        metrics="T07_COMMON_ELIGIBLE_V1",
    )
    return {
        "INDICATORS_V1": ("ALGORITHM", algorithm),
        "EVAL_V1": ("EVALUATION", evaluation),
        "TREND_V1": (
            "STRATEGY",
            dict(
                algorithm="INDICATORS_V1",
                evaluation="EVAL_V1",
                code_hash=code_hash,
                up_rsi=["50", "70"],
                down_rsi=["30", "50"],
                rsi_bounds="OPEN",
                relative_volume_min="1",
                atr_filter=False,
                hourly_filter=False,
                rules="EMA_ORDER_CLOSE_VS_FAST_SLOW_SLOPE_RSI_RELATIVE_VOLUME",
            ),
        ),
        "BASE_PREV_RETURN_V1": (
            "STRATEGY",
            dict(
                algorithm="INDICATORS_V1",
                evaluation="EVAL_V1",
                code_hash=code_hash,
                rules="SIGN_CURRENT_CLOSE_MINUS_PREVIOUS_CLOSE_ZERO_ABSTAIN",
                eligibility="SAME_AS_TREND_V1",
            ),
        ),
    }


def seed_versions(engine):
    with Session(engine) as session, session.begin():
        for key, (kind, manifest) in manifests().items():
            session.execute(
                insert(AnalysisVersion)
                .values(key=key, kind=kind, manifest=manifest, digest=digest(manifest))
                .on_conflict_do_nothing(index_elements=["key"])
            )
            existing = session.get(AnalysisVersion, key)
            if existing.manifest != manifest or existing.digest != digest(manifest):
                raise ValueError("IMMUTABLE_VERSION_MISMATCH")
        for name, version in (("TREND", "TREND_V1"), ("BASELINE", "BASE_PREV_RETURN_V1")):
            session.execute(
                insert(ActiveStrategy)
                .values(name=name, version_key=version)
                .on_conflict_do_nothing(index_elements=["name"])
            )


def active_versions(session):
    pointers = dict(session.execute(select(ActiveStrategy.name, ActiveStrategy.version_key)).all())
    if set(pointers) != {"TREND", "BASELINE"}:
        raise ValueError("ACTIVE_STRATEGY_NOT_CONFIGURED")
    keys = [pointers["TREND"], pointers["BASELINE"], "INDICATORS_V1", "EVAL_V1"]
    validate_versions(session, keys)
    return keys


def validate_versions(session, keys):
    expected = manifests()
    if len(keys) != 4 or keys[:2] != ["TREND_V1", "BASE_PREV_RETURN_V1"]:
        raise ValueError("UNSUPPORTED_STRATEGY_VERSION")
    if keys[2:] != ["INDICATORS_V1", "EVAL_V1"]:
        raise ValueError("UNSUPPORTED_ANALYSIS_VERSION")
    for key in keys:
        version = session.get(AnalysisVersion, key)
        if version is None or version.manifest != expected[key][1]:
            raise ValueError("IMMUTABLE_VERSION_MISMATCH")
