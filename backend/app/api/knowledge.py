from __future__ import annotations

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.deps import audit, get_current_user, get_db, require_role
from app.models import KnowledgeChunk, KnowledgeDocument, User
from app.rag import store
from app.rag.chunking import extract_text
from app.rag.embeddings import get_embedder
from app.schemas import DocumentCreate, DocumentOut

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])
DOC_TYPES = {"service_doc", "runbook", "incident_report", "postmortem", "failure_pattern"}
MAX_UPLOAD = 5 * 1024 * 1024


def _doc_out(db: Session, d: KnowledgeDocument) -> dict:
    n = db.scalar(select(func.count()).select_from(KnowledgeChunk).where(KnowledgeChunk.document_id == d.id))
    return {**DocumentOut.model_validate(d).model_dump(), "chunk_count": n or 0}


@router.get("/documents")
def list_documents(doc_type: str | None = None, service: str | None = None, q: str | None = Query(default=None, max_length=200),
                   db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    stmt = select(KnowledgeDocument)
    if doc_type:
        stmt = stmt.where(KnowledgeDocument.doc_type == doc_type)
    if service:
        stmt = stmt.where(KnowledgeDocument.service == service)
    if q:
        stmt = stmt.where(or_(KnowledgeDocument.title.ilike(f"%{q}%"), KnowledgeDocument.content.ilike(f"%{q}%")))
    return [_doc_out(db, d) for d in db.scalars(stmt.order_by(KnowledgeDocument.doc_type, KnowledgeDocument.title)).all()]


@router.get("/documents/{doc_id}")
def get_document(doc_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    d = db.get(KnowledgeDocument, doc_id)
    if not d:
        raise HTTPException(404, "Document not found")
    return {**_doc_out(db, d), "content": d.content, "metadata": d.meta,
            "chunks": [{"id": c.id, "index": c.chunk_index, "heading": c.heading, "content": c.content,
                        "token_count": c.token_count, "embedding_model": c.embedding_model} for c in d.chunks]}


@router.post("/documents", status_code=status.HTTP_201_CREATED, summary="Ingest a text/markdown document")
def create_document(body: DocumentCreate, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require_role("engineer"))):
    doc = store.ingest_document(db, title=body.title, content=body.content, doc_type=body.doc_type, service=body.service,
                                tags=body.tags, source_uri=body.source_uri or f"upload://{body.title}", created_by=user.id)
    audit(db, user, "knowledge.create", "document", str(doc.id), {"title": body.title}, request)
    db.flush()
    return _doc_out(db, doc)


@router.post("/upload", status_code=status.HTTP_201_CREATED, summary="Upload a file (.md, .txt, .pdf, ...) for ingestion")
async def upload_document(request: Request, file: UploadFile = File(...), doc_type: str = Form("runbook"),
                          service: str | None = Form(None), title: str | None = Form(None),
                          db: Session = Depends(get_db), user: User = Depends(require_role("engineer"))):
    if doc_type not in DOC_TYPES:
        raise HTTPException(422, f"doc_type must be one of {sorted(DOC_TYPES)}")
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "File too large (max 5 MB)")
    try:
        text = extract_text(file.filename or "upload.txt", data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if len(text.strip()) < 10:
        raise HTTPException(422, "No extractable text found")
    doc = store.ingest_document(db, title=title or (file.filename or "Uploaded document"), content=text, doc_type=doc_type,
                                service=service or None, tags=["uploaded"], source_uri=f"upload://{file.filename}",
                                meta={"filename": file.filename, "bytes": len(data)}, created_by=user.id)
    audit(db, user, "knowledge.upload", "document", str(doc.id), {"filename": file.filename}, request)
    db.flush()
    return _doc_out(db, doc)


@router.delete("/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(doc_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))):
    d = db.get(KnowledgeDocument, doc_id)
    if not d:
        raise HTTPException(404, "Document not found")
    db.delete(d)
    audit(db, user, "knowledge.delete", "document", str(doc_id), {"title": d.title}, request)


@router.get("/search", summary="Hybrid vector + keyword search with source attribution")
def search(q: str = Query(min_length=2, max_length=500), doc_type: list[str] | None = Query(default=None),
           service: str | None = None, top_k: int = Query(default=5, ge=1, le=20),
           db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    hits = store.search(db, q, doc_types=doc_type, service=service, top_k=top_k)
    return {"query": q, "embedding_model": get_embedder().model_name, "results": [h.as_dict() for h in hits]}


@router.post("/reindex", summary="Re-embed all documents with the active embedding model")
def reindex(request: Request, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))):
    result = store.reindex_all(db)
    audit(db, user, "knowledge.reindex", "knowledge", None, result, request)
    return result
