import json
import uuid
from pathlib import Path

from scripts.integration_validator import NAMESPACE, validate


def _fixture(tmp_path: Path, *, bad_hash=False, translated=False):
    (tmp_path / "data/processed").mkdir(parents=True)
    (tmp_path / "data/raw/SRC001/r1").mkdir(parents=True)
    raw = tmp_path / "data/raw/SRC001/r1/a.md"
    raw.write_text("原始内容", encoding="utf-8")
    content = "## 测试\n正文"
    did = str(uuid.uuid5(NAMESPACE, "SRC001:chapter/a.md"))
    doc = {"document_id": did, "version_id": str(uuid.uuid5(NAMESPACE, f"{did}:1")), "version": 1,
           "source_id": "SRC001", "title": "测试", "category": "audio_dsp", "subcategory": "fourier",
           "language": "zh-CN", "original_language": "zh-CN", "content": content, "keywords": ["FFT"],
           "canonical_locator": "chapter/a.md", "source_url": None, "source_revision": "r1", "raw_path": "data/raw/SRC001/r1/a.md",
           "section_path": "测试", "page_start": None, "page_end": None, "author": None, "license": "CC BY-SA",
           "raw_hash": __import__("hashlib").sha256(raw.read_bytes()).hexdigest(),
           "content_hash": "0" * 64 if bad_hash else __import__("hashlib").sha256(content.encode()).hexdigest(),
           "translation_status": "translated" if translated else "not_required", "translation_origin": "audiomind" if translated else "native", "review_status": "pending", "state": "pending_review", "collected_at": "2026-01-01T00:00:00Z"}
    (tmp_path / "data/processed/documents.jsonl").write_text(json.dumps(doc, ensure_ascii=False) + "\n", encoding="utf-8")
    (tmp_path / "data/sources.jsonl").write_text(json.dumps({"source_id":"SRC001","license_verified":True,"enabled":True,"allowed_use":["classroom_noncommercial"]}) + "\n", encoding="utf-8")
    (tmp_path / "data/processed/translation_meta.jsonl").write_text("", encoding="utf-8")


def test_valid_fixture_passes(tmp_path):
    _fixture(tmp_path)
    assert not any(x.status == "FAIL" for x in validate(tmp_path))


def test_bad_hash_is_fail(tmp_path):
    _fixture(tmp_path, bad_hash=True)
    assert any(x.check == "INT-02" and x.status == "FAIL" for x in validate(tmp_path))


def test_missing_translation_is_blocked(tmp_path):
    _fixture(tmp_path, translated=True)
    assert any(x.check == "INT-03" and x.status == "BLOCKED" for x in validate(tmp_path))


def test_path_escape_is_rejected(tmp_path):
    _fixture(tmp_path)
    p = tmp_path / "data/processed/documents.jsonl"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["raw_path"] = "../outside.txt"
    p.write_text(json.dumps(doc, ensure_ascii=False) + "\n", encoding="utf-8")
    assert any(x.check == "INT-14" and x.status == "FAIL" for x in validate(tmp_path))


def _write_collection(root, name, docs):
    path = (root / "data/rejected" / "documents.jsonl") if name == "archive.jsonl" else (root / "data/processed" / name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in docs) + "\n", encoding="utf-8")


def _collection_docs(tmp_path):
    _fixture(tmp_path)
    doc = json.loads((tmp_path / "data/processed/documents.jsonl").read_text(encoding="utf-8"))
    return doc


def test_candidate_rejected_fails(tmp_path):
    doc = _collection_docs(tmp_path); doc["review_status"] = doc["state"] = "rejected"
    _write_collection(tmp_path, "candidates.jsonl", [doc])
    assert any(x.check == "INT-08" for x in validate(tmp_path, collection="candidate"))


def test_archive_pending_fails(tmp_path):
    doc = _collection_docs(tmp_path)
    _write_collection(tmp_path, "archive.jsonl", [doc])
    assert any(x.check == "INT-08" for x in validate(tmp_path, collection="archive"))


def test_archive_rejected_passes_state_rule(tmp_path):
    doc = _collection_docs(tmp_path); doc["review_status"] = doc["state"] = "rejected"
    _write_collection(tmp_path, "archive.jsonl", [doc])
    assert not any(x.check == "INT-08" for x in validate(tmp_path, collection="archive"))


def test_complete_allows_pending_and_rejected(tmp_path):
    doc = _collection_docs(tmp_path); rejected = dict(doc); rejected["document_id"] = str(uuid.uuid5(NAMESPACE, "SRC001:other")); rejected["version_id"] = str(uuid.uuid5(NAMESPACE, f"{rejected['document_id']}:1")); rejected["canonical_locator"] = "other"; rejected["review_status"] = rejected["state"] = "rejected"
    _write_collection(tmp_path, "documents.jsonl", [doc, rejected]); _write_collection(tmp_path, "candidates.jsonl", [doc]); _write_collection(tmp_path, "archive.jsonl", [rejected])
    assert not any(x.check == "INT-08" for x in validate(tmp_path, collection="complete"))


def test_complete_illegal_state_fails(tmp_path):
    doc = _collection_docs(tmp_path); doc["state"] = "indexed"
    _write_collection(tmp_path, "documents.jsonl", [doc]); _write_collection(tmp_path, "candidates.jsonl", [doc]); _write_collection(tmp_path, "archive.jsonl", [])
    assert any(x.check == "INT-08" for x in validate(tmp_path, collection="complete"))


def test_candidate_archive_duplicate_fails(tmp_path):
    doc = _collection_docs(tmp_path); rejected = dict(doc); rejected["review_status"] = rejected["state"] = "rejected"
    _write_collection(tmp_path, "documents.jsonl", [doc]); _write_collection(tmp_path, "candidates.jsonl", [doc]); _write_collection(tmp_path, "archive.jsonl", [rejected])
    assert any("重复" in x.reason for x in validate(tmp_path, collection="complete"))


def test_candidate_archive_omission_fails(tmp_path):
    doc = _collection_docs(tmp_path); _write_collection(tmp_path, "documents.jsonl", [doc]); _write_collection(tmp_path, "candidates.jsonl", []); _write_collection(tmp_path, "archive.jsonl", [])
    assert any("覆盖" in x.reason for x in validate(tmp_path, collection="complete"))


def test_archive_missing_schema_fails(tmp_path):
    doc = _collection_docs(tmp_path); del doc["content_hash"]
    _write_collection(tmp_path, "archive.jsonl", [doc])
    assert any(x.check == "INT-01" for x in validate(tmp_path, collection="archive"))
