"""按 DATA_SPEC 生成可追溯的父子文本块。"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ChunkConfig:
    parent_size: int = 1200
    child_size: int = 300
    overlap: int = 50
    config_version: str = "v1-1200-300-50"


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sections(content: str) -> list[tuple[str, str, int]]:
    matches = list(re.finditer(r"(?m)^#{1,6}\s+(.+?)\s*$", content))
    if not matches:
        return [("", content, 0)]
    out = []
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        out.append((match.group(1).strip(), content[match.start():end].strip(), match.start()))
    return out


def _windows(text: str, size: int, overlap: int) -> list[tuple[str, int, int]]:
    if size <= overlap or size <= 0:
        raise ValueError("size 必须大于 overlap 且为正数")
    result, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        result.append((text[start:end], start, end))
        if end == len(text):
            break
        start = end - overlap
    return result


def chunk_document(document: dict, config: ChunkConfig = ChunkConfig(), excluded_sections: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    """返回 parents, children；不改变输入对象，不写文件。"""
    content = str(document["content"])
    parents: list[dict] = []
    children: list[dict] = []
    parent_index = 0
    excluded_sections = excluded_sections or set()
    for section_path, section, section_offset in _sections(content):
        if section_path in excluded_sections:
            continue
        for parent_text, local_start, local_end in _windows(section, config.parent_size, 0):
            parent_id = hashlib.sha256(f"{document['version_id']}:{parent_index}:{config.config_version}".encode()).hexdigest()
            parent = {
                "parent_id": parent_id, "document_id": document["document_id"], "version_id": document["version_id"],
                "parent_index": parent_index, "section_path": section_path, "content": parent_text,
                "source_locator": document["canonical_locator"], "page_start": document.get("page_start"),
                "page_end": document.get("page_end"), "char_start": section_offset + local_start,
                "char_end": section_offset + local_end, "content_hash": _hash(parent_text),
            }
            parents.append(parent)
            for child_index, (child_text, child_start, child_end) in enumerate(_windows(parent_text, config.child_size, config.overlap)):
                chunk_id = hashlib.sha256(f"{parent_id}:{child_index}:{config.config_version}".encode()).hexdigest()
                children.append({
                    "chunk_id": chunk_id, "parent_id": parent_id, "document_id": document["document_id"],
                    "version_id": document["version_id"], "child_index": child_index, "text": child_text,
                    "search_text": f"{section_path}\n{child_text}".strip(), "category": document["category"],
                    "subcategory": document["subcategory"], "language": document["language"],
                    "section_path": section_path, "char_start": parent["char_start"] + child_start,
                    "char_end": parent["char_start"] + child_end, "content_hash": _hash(child_text),
                })
            parent_index += 1
    return parents, children
