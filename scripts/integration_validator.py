"""AudioMind 数据交接只读校验器。

只读取外部交接目录，不批准、导入、删除或修改任何数据。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

NAMESPACE = uuid.UUID("2f4a1b3c-5d6e-4f7a-8b9c-0d1e2f3a4b5c")
D03_FIELDS = [
    "document_id", "version_id", "version", "source_id", "title", "category",
    "subcategory", "language", "original_language", "content", "keywords",
    "canonical_locator", "source_url", "source_revision", "raw_path", "section_path",
    "page_start", "page_end", "author", "license", "raw_hash", "content_hash",
    "translation_status", "translation_origin", "review_status", "state", "collected_at",
]
SUBCATEGORIES = {
    "music_theory": {"basic_theory", "harmony", "counterpoint", "musical_form", "orchestration"},
    "audio_dsp": {"sampling", "fourier", "time_frequency", "audio_features", "filtering"},
    "music_ai": {"audio_classification", "audio_codec", "audio_tokenizer", "music_generation", "model_architecture"},
}


@dataclass
class Finding:
    status: str
    check: str
    reason: str
    document_id: str | None = None
    files: list[str] = field(default_factory=list)
    suggestion: str = ""


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))


def _sha_text(text: str) -> str:
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()


def _read_jsonl(path: Path) -> tuple[list[dict[str, Any]], list[Finding]]:
    rows, findings = [], []
    if not path.exists():
        return [], [Finding("BLOCKED", "file", "缺少必需文件", files=[str(path)], suggestion="补齐交接文件")]
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError("JSON 行不是对象")
            rows.append(value)
        except (json.JSONDecodeError, ValueError) as exc:
            findings.append(Finding("FAIL", "jsonl", f"第 {line_no} 行无效: {exc}", files=[str(path)]))
    return rows, findings


def validate(root: Path, commercial: bool = False, mode: str = "pre", collection: str = "candidate") -> list[Finding]:
    findings: list[Finding] = []
    doc_name = {"complete": "documents.jsonl", "candidate": "candidates.jsonl", "archive": "documents.jsonl", "index": "approved.jsonl"}.get(collection, "documents.jsonl")
    base_dir = root / "data/rejected" if collection == "archive" else root / "data/processed"
    selected = base_dir / doc_name
    if not selected.exists() and collection in {"candidate", "complete"}:
        selected = root / "data/processed/documents.jsonl"
    docs, json_errors = _read_jsonl(selected)
    findings.extend(json_errors)
    sources, source_errors = _read_jsonl(root / "data/sources.jsonl")
    findings.extend(source_errors)
    translations, translation_errors = _read_jsonl(root / "data/processed/translation_meta.jsonl")
    findings.extend(translation_errors)
    source_map = {str(x.get("source_id")): x for x in sources}
    trans_map = {(str(x.get("source_id")), str(x.get("canonical_locator"))): x for x in translations}
    seen_docs: set[str] = set()
    seen_versions: set[str] = set()
    versions: dict[str, list[dict[str, Any]]] = {}
    for doc in docs:
        did = str(doc.get("document_id", ""))
        vid = str(doc.get("version_id", ""))
        if set(doc) != set(D03_FIELDS):
            findings.append(Finding("FAIL", "INT-01", "D03 字段集合不匹配", did, suggestion="按正式契约修正字段，不新增自定义字段"))
        if did in seen_docs or vid in seen_versions:
            findings.append(Finding("FAIL", "INT-11", "document_id 或 version_id 重复", did))
        seen_docs.add(did); seen_versions.add(vid)
        try:
            expected_did = str(uuid.uuid5(NAMESPACE, f"{doc['source_id']}:{doc['canonical_locator']}"))
            expected_vid = str(uuid.uuid5(NAMESPACE, f"{did}:{doc['version']}"))
            if did != expected_did or vid != expected_vid:
                findings.append(Finding("FAIL", "INT-02", "UUIDv5 ID 不匹配", did, suggestion="重新计算 document_id/version_id"))
        except (KeyError, ValueError, TypeError):
            findings.append(Finding("FAIL", "INT-02", "ID 输入缺失或非法", did))
        if doc.get("category") not in SUBCATEGORIES or doc.get("subcategory") not in SUBCATEGORIES.get(doc.get("category"), set()):
            findings.append(Finding("FAIL", "INT-01", "分类或子类不在正式枚举", did))
        if not isinstance(doc.get("keywords"), list) or not all(isinstance(x, str) for x in doc["keywords"]):
            findings.append(Finding("FAIL", "INT-01", "keywords 必须为字符串数组", did))
        expected_states = {
            "candidate": {("pending", "pending_review")},
            "archive": {("rejected", "rejected")},
            "index": {("approved", "indexed")},
        }
        if collection in expected_states and (doc.get("review_status"), doc.get("state")) not in expected_states[collection]:
            findings.append(Finding("FAIL", "INT-08", f"{collection} 集合状态不符合专属规则", did, suggestion="按集合要求保留完整 D03 记录"))
        if collection == "complete" and (doc.get("review_status"), doc.get("state")) not in {("pending", "pending_review"), ("rejected", "rejected")}:
            findings.append(Finding("FAIL", "INT-08", "Complete 存在非法状态", did))
        if doc.get("content_hash") != _sha_text(str(doc.get("content", ""))):
            findings.append(Finding("FAIL", "INT-02", "content_hash 重算不一致", did))
        raw = (root / str(doc.get("raw_path", ""))).resolve()
        try:
            raw.relative_to(root.resolve())
        except ValueError:
            findings.append(Finding("FAIL", "INT-14", "raw_path 越出交接根目录", did, files=[str(raw)]))
            raw = root / "__blocked__"
        if doc.get("raw_hash") and raw.exists() and hashlib.sha256(raw.read_bytes()).hexdigest() != doc["raw_hash"]:
            findings.append(Finding("FAIL", "INT-02", "raw_hash 不一致", did, files=[str(raw)]))
        elif doc.get("raw_hash") and not raw.exists():
            findings.append(Finding("BLOCKED", "INT-14", "raw_path 不存在，无法核验 raw_hash", did, files=[str(raw)]))
        src = source_map.get(str(doc.get("source_id")))
        if not src or src.get("license_verified") is not True or src.get("enabled") is not True or not src.get("allowed_use"):
            findings.append(Finding("BLOCKED", "INT-09", "来源许可未明确核验或未启用", did, suggestion="补齐许可证据并人工批准来源范围"))
        elif commercial and "commercial" not in str(src.get("allowed_use")):
            findings.append(Finding("BLOCKED", "INT-09", "商业配置拒绝非商业来源", did))
        meta_for_origin = trans_map.get((str(doc.get("source_id")), str(doc.get("canonical_locator"))))
        origin = doc.get("translation_origin") or (meta_for_origin or {}).get("translation_origin")
        if origin not in {"native", "upstream", "audiomind"}:
            findings.append(Finding("BLOCKED", "INT-03", "translation_origin 缺失或非法", did, suggestion="按契约1.1填入 native/upstream/audiomind"))
        elif (doc.get("translation_status") == "not_required") != (origin == "native"):
            findings.append(Finding("FAIL", "INT-04", "translation_status 与 translation_origin 不匹配", did))
        if doc.get("translation_status") == "translated":
            meta = meta_for_origin
            required = ("reviewer", "reviewed_at")
            if origin == "audiomind":
                required += ("model", "model_version", "prompt_version", "translated_at")
            if origin == "upstream":
                required += ("original_locator",)
            if not meta or any(not meta.get(k) for k in required):
                findings.append(Finding("BLOCKED", "INT-03", "译文元数据缺失或审核字段不完整", did, suggestion="补齐契约1.1条件字段；上游译文不填不存在的AI字段"))
            elif any(meta.get(k) != doc.get(k) for k in ("document_id", "version_id", "content_hash")):
                findings.append(Finding("FAIL", "INT-07", "翻译元数据未绑定当前文档版本或正文哈希", did))
        if collection == "candidate" and (doc.get("review_status") == "rejected" or doc.get("state") == "rejected"):
            findings.append(Finding("FAIL", "INT-08", "rejected 记录不得进入候选集", did))
        if collection == "index" and (doc.get("review_status") != "approved" or doc.get("state") != "indexed"):
            findings.append(Finding("FAIL", "INT-08", "索引资格集必须为 approved/indexed", did))
        if mode == "pre" and (doc.get("review_status") == "approved" or doc.get("state") == "approved"):
            findings.append(Finding("FAIL", "INT-08", "审核前输入出现 approved 状态", did))
        versions.setdefault(did, []).append(doc)
    if collection == "complete":
        candidate, _ = _read_jsonl(root / "data/processed/candidates.jsonl")
        archive, _ = _read_jsonl(root / "data/rejected/documents.jsonl")
        complete_ids = {str(x.get("document_id")) for x in docs}
        candidate_ids = {str(x.get("document_id")) for x in candidate}
        archive_ids = {str(x.get("document_id")) for x in archive}
        if candidate_ids & archive_ids:
            findings.append(Finding("FAIL", "INT-08", "Candidate 与 Archive document_id 重复"))
        if candidate_ids | archive_ids != complete_ids:
            findings.append(Finding("FAIL", "INT-08", "Candidate 与 Archive 合并未完整覆盖 Complete"))
    for did, rows in versions.items():
        numbers = sorted(int(x.get("version", 0)) for x in rows if str(x.get("version", "")).isdigit())
        if numbers and numbers != list(range(min(numbers), max(numbers) + 1)):
            findings.append(Finding("BLOCKED", "INT-12", "版本链存在缺口，缺少历史快照", did, suggestion="提交上一快照或声明 baseline"))
    if not findings:
        findings.append(Finding("PASS", "INT-01..INT-14", "契约级只读校验通过；外部数据库/索引测试未执行"))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="AudioMind 数据交接只读校验器")
    parser.add_argument("root", type=Path, help="外部交接目录")
    parser.add_argument("--commercial", action="store_true", help="按商业发布配置筛选")
    parser.add_argument("--mode", choices=("pre", "post"), default="pre", help="审核前或审核后模式")
    parser.add_argument("--collection", choices=("complete", "candidate", "archive", "index"), default="candidate", help="交付集合类型")
    args = parser.parse_args()
    findings = validate(args.root.resolve(), commercial=args.commercial, mode=args.mode, collection=args.collection)
    for item in findings:
        suffix = f" doc={item.document_id}" if item.document_id else ""
        print(f"{item.status:7} {item.check:12} {item.reason}{suffix}")
        if item.files: print(f"          files: {', '.join(item.files)}")
        if item.suggestion: print(f"          suggestion: {item.suggestion}")
    return 1 if any(x.status in {"FAIL", "BLOCKED"} for x in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
