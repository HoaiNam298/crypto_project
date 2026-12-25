from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.service import AuthError
from app.backtests.models import EvaluationRelease
from app.backtests.releases import freeze_release, publish_release


class FreezeRequest(BaseModel):
    dataset_version: str = Field(pattern=r"^[a-f0-9]{64}$")


def evaluation_router(engine, auth):
    router = APIRouter(prefix="/api/v1", tags=["evaluations"])

    @router.post("/admin/evaluations/freeze", status_code=201)
    def freeze(request: Request, body: FreezeRequest):
        user = auth.admin(request)
        try:
            release_id = freeze_release(engine, user.id, body.dataset_version)
        except ValueError:
            raise AuthError(
                409, "FREEZE_VERIFICATION_FAILED", "Dataset or protocol verification failed."
            ) from None
        return dict(data=dict(release_id=release_id), request_id=request.state.request_id)

    @router.post("/admin/evaluations/{release_id}/publish")
    def publish(request: Request, release_id: str):
        user = auth.admin(request)
        try:
            report = publish_release(engine, user.id, release_id)
        except ValueError:
            raise AuthError(
                409,
                "EVALUATION_NOT_READY",
                "All frozen runs, audits and reproduction must pass before publishing.",
            ) from None
        return dict(data=report, request_id=request.state.request_id)

    @router.get("/evaluations/{release_id}")
    def get_report(request: Request, release_id: str):
        user = auth.current_user(request)
        with Session(engine) as session:
            release = session.get(EvaluationRelease, release_id)
            if release is None or (release.report is None and release.owner_id != user.id):
                raise AuthError(404, "NOT_FOUND", "Evaluation not found.")
            return dict(
                data=dict(
                    id=release.id,
                    freeze_at=release.created_at.isoformat(),
                    manifest=release.manifest,
                    report=release.report,
                    published_at=release.published_at.isoformat() if release.published_at else None,
                ),
                request_id=request.state.request_id,
            )

    @router.get("/evaluations")
    def list_reports(request: Request):
        auth.current_user(request)
        with Session(engine) as session:
            releases = session.scalars(
                select(EvaluationRelease)
                .where(EvaluationRelease.report.is_not(None))
                .order_by(EvaluationRelease.published_at.desc())
                .limit(20)
            )
            return dict(
                data=[
                    dict(
                        id=r.id,
                        dataset_version=r.dataset_version,
                        report_digest=r.report["report_digest"],
                        evidence_status="EVALUATED",
                        published_at=r.published_at.isoformat(),
                    )
                    for r in releases
                ],
                request_id=request.state.request_id,
            )

    return router
