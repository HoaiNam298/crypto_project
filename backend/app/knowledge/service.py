from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, HttpUrl, model_validator

from app.decisions.versions import digest, manifests

CATALOG = Path(__file__).with_name("content_v1.json")


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Literal["EMA", "RSI", "ATR", "RELATIVE_VOLUME"]
    title: str
    definition: str
    project_formula: str
    project_usage: str
    limitations: str
    source_notes: str
    publisher: str
    source_url: HttpUrl


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content_version: Literal["KB_V1"]
    algorithm_version: Literal["INDICATORS_V1"]
    review_status: Literal["DRAFT", "SOURCE_CHECKED"]
    verified_at: datetime
    expert_reviewed: Literal[False]
    documents: list[Document]

    @model_validator(mode="after")
    def validate_sources(self):
        ids = [d.id for d in self.documents]
        if len(ids) != len(set(ids)) or set(ids) != {"EMA", "RSI", "ATR", "RELATIVE_VOLUME"}:
            raise ValueError("KNOWLEDGE_IDS_INVALID")
        if self.verified_at.utcoffset() is None or self.verified_at > datetime.now(UTC):
            raise ValueError("KNOWLEDGE_VERIFICATION_TIME_INVALID")
        if any(d.source_url.scheme != "https" or not d.publisher.strip() for d in self.documents):
            raise ValueError("KNOWLEDGE_SOURCE_INVALID")
        return self


def knowledge_catalog(path=CATALOG):
    catalog = Catalog.model_validate_json(Path(path).read_text(encoding="utf8"))
    if catalog.review_status != "SOURCE_CHECKED":
        return []
    metadata = catalog.model_dump(mode="json", exclude={"documents"})
    data = []
    for document in catalog.documents:
        item = dict(
            **document.model_dump(mode="json"),
            **metadata,
            knowledge_ref=f"{catalog.content_version}:{document.id}",
            algorithm_manifest_digest=digest(manifests()["INDICATORS_V1"][1]),
        )
        item["content_digest"] = digest(item)
        data.append(item)
    return data


def get_document(identifier, path=CATALOG):
    return next((d for d in knowledge_catalog(path) if d["id"] == identifier), None)
