"""Small, local and provider-independent retrieval layer.

It deliberately uses lexical retrieval instead of an embedding API: adding or
searching knowledge never depends on the currently selected LLM/API key.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from app.text import fold


def _tokens(text: str) -> set[str]:
    return {word for word in re.findall(r"[\wçğıöşüÇĞİÖŞÜ-]{2,}", fold(text))}


@dataclass(frozen=True)
class RagHit:
    document_id: str
    title: str
    content: str
    score: float
    metadata: dict[str, str]


class LocalRagStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS rag_chunks (
                chunk_id TEXT PRIMARY KEY, document_id TEXT NOT NULL, title TEXT NOT NULL,
                content TEXT NOT NULL, metadata TEXT NOT NULL)"""
            )
            connection.commit()
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def add_document(self, title: str, content: str, metadata: dict[str, str] | None = None) -> str:
        document_id = f"doc_{uuid4().hex[:16]}"
        clean = " ".join(content.split())
        chunks = [clean[index : index + 1200] for index in range(0, len(clean), 1000)] or [""]
        connection = self._connect()
        try:
            for index, chunk in enumerate(chunks):
                connection.execute(
                    "INSERT INTO rag_chunks VALUES (?, ?, ?, ?, ?)",
                    (f"{document_id}_{index}", document_id, title.strip(), chunk, json.dumps(metadata or {}, ensure_ascii=False)),
                )
            connection.commit()
        finally:
            connection.close()
        return document_id

    def search(self, query: str, limit: int = 5) -> list[RagHit]:
        terms = _tokens(query)
        if not terms:
            return []
        connection = self._connect()
        try:
            rows = connection.execute("SELECT document_id, title, content, metadata FROM rag_chunks").fetchall()
        finally:
            connection.close()
        hits: list[RagHit] = []
        for document_id, title, content, metadata in rows:
            content_terms = _tokens(f"{title} {content}")
            score = len(terms & content_terms) / len(terms)
            if score:
                hits.append(RagHit(document_id, title, content, score, json.loads(metadata)))
        return sorted(hits, key=lambda hit: hit.score, reverse=True)[:limit]
