"""Knowledge base ingestion and hybrid (vector + lexical) retrieval over pgvector."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import KnowledgeChunk, KnowledgeDocument
from app.rag.chunking import chunk_text
from app.rag.embeddings import get_embedder, tokenize


def ingest_document(
    db: Session,
    *,
    title: str,
    content: str,
    doc_type: str,
    service: str | None = None,
    tags: list[str] | None = None,
    source_uri: str = "",
    meta: dict | None = None,
    created_by: int | None = None,
) -> KnowledgeDocument:
    doc = KnowledgeDocument(title=title, content=content, doc_type=doc_type, service=service, tags=tags or [],
                            source_uri=source_uri, meta=meta or {}, created_by=created_by)
    db.add(doc)
    db.flush()
    _index_document(db, doc)
    return doc


def _index_document(db: Session, doc: KnowledgeDocument) -> int:
    embedder = get_embedder()
    chunks = chunk_text(doc.content, title=doc.title)
    vectors = embedder.embed([c.content for c in chunks], task="document") if chunks else []
    for c, v in zip(chunks, vectors):
        db.add(KnowledgeChunk(document_id=doc.id, chunk_index=c.index, heading=c.heading, content=c.content,
                              token_count=c.token_estimate, embedding=v, embedding_model=embedder.model_name))
    return len(chunks)


def reindex_all(db: Session) -> dict:
    db.execute(delete(KnowledgeChunk))
    docs = db.scalars(select(KnowledgeDocument)).all()
    total = sum(_index_document(db, d) for d in docs)
    return {"documents": len(docs), "chunks": total, "embedding_model": get_embedder().model_name}


@dataclass
class SearchHit:
    chunk_id: int
    document_id: int
    title: str
    doc_type: str
    service: str | None
    source_uri: str
    heading: str
    content: str
    vector_score: float
    keyword_score: float
    score: float

    def as_dict(self) -> dict:
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


def search(
    db: Session,
    query: str,
    *,
    doc_types: list[str] | None = None,
    service: str | None = None,
    top_k: int = 5,
    candidates: int = 25,
    alpha: float = 0.75,
) -> list[SearchHit]:
    """Cosine-similarity search (pgvector HNSW) re-ranked with lexical overlap.

    score = alpha * vector_similarity + (1 - alpha) * keyword_overlap
    """
    embedder = get_embedder()
    qvec = embedder.embed([query], task="query")[0]
    distance = KnowledgeChunk.embedding.cosine_distance(qvec).label("distance")
    stmt = (
        select(KnowledgeChunk, KnowledgeDocument, distance)
        .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
        .where(KnowledgeChunk.embedding_model == embedder.model_name)
        .order_by(distance)
        .limit(candidates)
    )
    if doc_types:
        stmt = stmt.where(KnowledgeDocument.doc_type.in_(doc_types))
    if service:
        stmt = stmt.where((KnowledgeDocument.service == service) | (KnowledgeDocument.service.is_(None)))
    qtokens = set(tokenize(query))
    hits: list[SearchHit] = []
    seen_docs: dict[int, int] = {}
    for chunk, doc, dist in db.execute(stmt).all():
        vscore = max(0.0, 1.0 - float(dist))
        ctoks = set(tokenize(chunk.content))
        kscore = len(qtokens & ctoks) / max(1, len(qtokens))
        hits.append(SearchHit(chunk.id, doc.id, doc.title, doc.doc_type, doc.service, doc.source_uri, chunk.heading,
                              chunk.content, vscore, kscore, alpha * vscore + (1 - alpha) * kscore))
    hits.sort(key=lambda h: h.score, reverse=True)
    # Diversity: at most 2 chunks per document.
    out: list[SearchHit] = []
    for h in hits:
        if seen_docs.get(h.document_id, 0) >= 2:
            continue
        seen_docs[h.document_id] = seen_docs.get(h.document_id, 0) + 1
        out.append(h)
        if len(out) >= top_k:
            break
    return out
