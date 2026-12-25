from fastapi import APIRouter, Request

from app.auth.service import AuthError
from app.knowledge.service import get_document, knowledge_catalog


def knowledge_router(auth):
    router = APIRouter(prefix="/api/v1", tags=["knowledge"])

    @router.get("/knowledge")
    def listing(request: Request):
        auth.current_user(request)
        return dict(data=knowledge_catalog(), request_id=request.state.request_id)

    @router.get("/knowledge/{identifier}")
    def detail(request: Request, identifier: str):
        auth.current_user(request)
        document = get_document(identifier)
        if document is None:
            raise AuthError(404, "KNOWLEDGE_NOT_FOUND", "Published knowledge document not found.")
        return dict(data=document, request_id=request.state.request_id)

    return router
