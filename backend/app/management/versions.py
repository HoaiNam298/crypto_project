"""Immutable deployment revisions of the approved, compiled v1 formulas only."""

from sqlalchemy import select

from app.decisions.models import ActiveStrategy, AnalysisVersion
from app.decisions.versions import digest, manifests
from app.decisions.versions import validate_versions as validate_base_versions
from app.management.models import StrategyRevision, VersionActivation


def template_key(session, key):
    if key in {"TREND_V1", "BASE_PREV_RETURN_V1"}:
        template = key
    else:
        revision = session.get(StrategyRevision, key)
        if revision is None:
            raise ValueError("UNREGISTERED_STRATEGY_VERSION")
        template = revision.template_key
    record = session.get(AnalysisVersion, key)
    expected = manifests()[template][1]
    if (
        record is None
        or record.kind != "STRATEGY"
        or record.manifest != expected
        or record.digest != digest(expected)
    ):
        raise ValueError("IMMUTABLE_VERSION_MISMATCH")
    return template


def validate_versions(session, keys):
    validate_base_versions(session, ["TREND_V1", "BASE_PREV_RETURN_V1", "INDICATORS_V1", "EVAL_V1"])
    if (
        len(keys) != 4
        or keys[2:] != ["INDICATORS_V1", "EVAL_V1"]
        or [template_key(session, k) for k in keys[:2]] != ["TREND_V1", "BASE_PREV_RETURN_V1"]
    ):
        raise ValueError("UNSUPPORTED_STRATEGY_VERSION")


def active_versions(session, *, reference_at=None, source_origin=None):
    pointers = {
        r.name: r.version_key
        for r in session.scalars(
            select(ActiveStrategy).order_by(ActiveStrategy.name).with_for_update()
        )
    }
    keys = []
    for slot in ("TREND", "BASELINE"):
        key = pointers[slot]
        if source_origin == "STREAM" and reference_at is not None:
            history = list(
                session.scalars(
                    select(VersionActivation)
                    .where(VersionActivation.slot == slot)
                    .order_by(VersionActivation.effective_from, VersionActivation.id)
                )
            )
            applicable = [h for h in history if h.effective_from <= reference_at]
            if applicable:
                key = applicable[-1].version_key
            elif history:
                key = history[0].previous_key
        keys.append(key)
    keys.extend(["INDICATORS_V1", "EVAL_V1"])
    validate_versions(session, keys)
    return keys
