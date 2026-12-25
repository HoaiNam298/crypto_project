"""T07 metric denominators; no annualization, trading returns or probability estimates."""

from decimal import Decimal, localcontext

from app.domain.analysis import NUMERIC_CONTEXT

STRATEGIES = ("TREND_V1", "BASE_PREV_RETURN_V1")
PREDICTIONS = ("UP", "DOWN", "ABSTAIN")
ACTUALS = ("UP", "DOWN", "FLAT")


def empty_counters():
    return dict(
        total=0,
        eligible=0,
        evaluated=0,
        invalid_reasons={},
        predicted={s: 0 for s in STRATEGIES},
        confusion={s: {p: {a: 0 for a in ACTUALS} for p in PREDICTIONS} for s in STRATEGIES},
        intersection_count=0,
        intersection_correct={s: 0 for s in STRATEGIES},
    )


def add_sample(counters, sample):
    counters["total"] += 1
    for reason in set(sample["invalid_reasons"]):
        reasons = counters["invalid_reasons"]
        reasons[reason] = reasons.get(reason, 0) + 1
    if not sample["analysis"]["eligible"]:
        return
    counters["eligible"] += 1
    for strategy, direction in sample["directions"].items():
        counters["predicted"][strategy] += direction != "ABSTAIN"
    if sample["evaluation_status"] != "EVALUATED":
        return
    counters["evaluated"] += 1
    for strategy, direction in sample["directions"].items():
        counters["confusion"][strategy][direction][sample["actual"]] += 1
    if all(d != "ABSTAIN" for d in sample["directions"].values()):
        counters["intersection_count"] += 1
        for strategy, direction in sample["directions"].items():
            counters["intersection_correct"][strategy] += direction == sample["actual"]


def ratio(numerator, denominator):
    with localcontext(NUMERIC_CONTEXT):
        return dict(
            numerator=numerator,
            denominator=denominator,
            value=str(Decimal(numerator) / denominator) if denominator else None,
            status="DEFINED" if denominator else "N/A",
        )


def report(counters):
    strategies = {}
    for strategy in STRATEGIES:
        matrix = counters["confusion"][strategy]
        directed = sum(sum(matrix[p].values()) for p in ("UP", "DOWN"))
        correct = matrix["UP"]["UP"] + matrix["DOWN"]["DOWN"]
        strategies[strategy] = dict(
            coverage=ratio(counters["predicted"][strategy], counters["eligible"]),
            hit_rate=ratio(correct, directed),
            precision={p: ratio(matrix[p][p], sum(matrix[p].values())) for p in ("UP", "DOWN")},
            recall={
                p: ratio(matrix[p][p], sum(matrix[d][p] for d in PREDICTIONS))
                for p in ("UP", "DOWN")
            },
            confusion=matrix,
            evaluated_directed_count=directed,
            abstain_evaluated_count=sum(matrix["ABSTAIN"].values()),
        )
    return dict(
        execution_mode="BACKTEST",
        evidence_status="EXPERIMENTAL",
        total_references=counters["total"],
        eligible_count=counters["eligible"],
        evaluated_count=counters["evaluated"],
        invalid_count=counters["total"] - counters["evaluated"],
        pending_count=0,
        invalid_reasons=counters["invalid_reasons"],
        reason_counts_may_overlap=True,
        strategies=strategies,
        common_set=dict(eligible_count=counters["eligible"], evaluated_count=counters["evaluated"]),
        common_directed_intersection=dict(
            evaluated_count=counters["intersection_count"],
            hit_rate={
                s: ratio(counters["intersection_correct"][s], counters["intersection_count"])
                for s in STRATEGIES
            },
        ),
        interpretation=(
            "Candle direction labels; not profit, calibrated probability "
            "or independent final-test evidence."
        ),
    )
