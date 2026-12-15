import hashlib
from pathlib import Path

from pydantic import BaseModel, Field, TypeAdapter

from .models import Asset, Chunk

MAX_BYTES = 20 * 1024 * 1024
MAX_TEXT = 120_000


class PdmChunk(BaseModel):
    id: int = Field(gt=0, strict=True)
    document_file_id: int = Field(gt=0, strict=True)
    page_no: int | None = Field(default=None, ge=1, strict=True)
    body: str = Field(min_length=1, max_length=12000)


def read_bytes(path: Path) -> bytes:
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"File exceeds 20 MiB: {path.name}")
    return path.read_bytes()


def load_documents(paths: list[Path]) -> list[dict]:
    chunks = []
    for path in paths:
        raw = read_bytes(path)
        doc_id = "doc-" + hashlib.sha256(raw).hexdigest()
        suffix = path.suffix.lower()
        if suffix == ".json":
            # PDM adapter: preserve doc_chunk.id, document_file_id and page_no.
            rows = TypeAdapter(list[PdmChunk]).validate_json(raw)
            for row in rows:
                chunks.append(Chunk(
                    id=f"pdm-{row.id}", document_id=f"file-{row.document_file_id}",
                    source=path.name, page=row.page_no, text=row.body,
                ))
            continue
        if suffix == ".pdf":
            from io import BytesIO
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(raw))
            if reader.is_encrypted:
                raise ValueError(f"Encrypted PDF is unsupported: {path.name}")
            if len(reader.pages) > 300:
                raise ValueError("PDF exceeds 300 pages; split the document first")
            pages = []
            for number, page in enumerate(reader.pages, 1):
                text = page.extract_text() or ""
                if not text.strip():
                    raise ValueError(f"No text on {path.name} page {number}; supply OCR text first")
                pages.append((number, text))
        elif suffix in {".txt", ".md"}:
            pages = [(None, raw.decode("utf-8-sig"))]
        else:
            raise ValueError(f"Unsupported document: {path.name}; use PDF, TXT, MD or PDM JSON")
        before = len(chunks)
        for page, text in pages:
            for start in range(0, len(text), 3500):
                piece = text[start:start + 4000].strip()
                if piece:
                    chunks.append(Chunk(id=f"{doc_id}-{page or 0}-{start}", document_id=doc_id,
                                        source=path.name, page=page, text=piece))
        if len(chunks) == before:
            raise ValueError(f"Document has no text: {path.name}")
    if not chunks:
        raise ValueError("At least one non-empty document is required")
    if len({c.id for c in chunks}) != len(chunks):
        raise ValueError("Duplicate documents or doc_chunk IDs")
    # shortcut: bounded whole-document context; add retrieval for larger corpora.
    if sum(len(c.text) for c in chunks) > MAX_TEXT:
        raise ValueError("Input exceeds 120,000 characters; split the input documents")
    return [c.model_dump(mode="json") for c in chunks]


def load_assets(path: Path | None) -> list[dict]:
    if path is None:
        return []
    assets = TypeAdapter(list[Asset]).validate_json(read_bytes(path))
    if len(assets) > 200 or len({a.id for a in assets}) != len(assets):
        raise ValueError("Asset manifest requires unique IDs and at most 200 assets")
    return [a.model_dump(mode="json") for a in assets]
