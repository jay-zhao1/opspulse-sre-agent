"""Text extraction and heading-aware chunking."""
from __future__ import annotations

import io
import re
from dataclasses import dataclass

HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")


@dataclass
class Chunk:
    index: int
    heading: str
    content: str

    @property
    def token_estimate(self) -> int:
        return max(1, len(self.content) // 4)


def extract_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    if name.endswith((".md", ".markdown", ".txt", ".log", ".rst", ".yaml", ".yml", ".json")):
        return data.decode("utf-8", errors="replace")
    raise ValueError(f"Unsupported file type: {filename}. Supported: .md .txt .pdf .log .rst .yaml .json")


def chunk_text(text: str, title: str = "", max_chars: int = 900, overlap: int = 120) -> list[Chunk]:
    """Split by markdown headings, then pack paragraphs up to ``max_chars``.

    Each chunk is prefixed with its document title and section heading so the
    embedding carries context ("contextual chunk headers").
    """
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in text.splitlines():
        m = HEADING_RE.match(line.strip())
        if m:
            sections.append((m.group(2).strip(), []))
        else:
            sections[-1][1].append(line)

    chunks: list[Chunk] = []
    for heading, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        buf = ""
        for para in paragraphs:
            while len(para) > max_chars:  # hard-split very long paragraphs
                head, para = para[:max_chars], para[max_chars - overlap :]
                chunks.append(_mk(len(chunks), title, heading, (buf + "\n\n" + head).strip() if buf else head))
                buf = ""
            if buf and len(buf) + len(para) + 2 > max_chars:
                chunks.append(_mk(len(chunks), title, heading, buf))
                buf = buf[-overlap:] + "\n\n" + para if overlap else para
            else:
                buf = f"{buf}\n\n{para}" if buf else para
        if buf:
            chunks.append(_mk(len(chunks), title, heading, buf))
    return chunks


def _mk(index: int, title: str, heading: str, body: str) -> Chunk:
    prefix = " > ".join(x for x in (title, heading) if x)
    return Chunk(index=index, heading=heading, content=f"{prefix}\n{body}".strip() if prefix else body)
