"""评估集读取、结构校验和泄漏检查。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

REQUIRED = {
    "sample_id", "category", "question_type", "difficulty", "question",
    "ground_truth", "reference_document_ids", "reference_parent_ids",
    "reference_version_ids", "answerable", "review_status",
}
ALLOWED_CATEGORIES = {"music_theory", "audio_dsp", "music_ai"}
ALLOWED_TYPES = {"definition", "comparison", "multi_topic", "reasoning", "code", "unanswerable"}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{number}: JSON 无效") from exc
        missing = REQUIRED - set(row)
        if missing:
            raise ValueError(f"{path}:{number}: 缺少字段 {sorted(missing)}")
        rows.append(row)
    return rows


def validate_split(rows: list[dict[str, Any]], split: str) -> list[str]:
    errors: list[str] = []
    sample_ids: set[str] = set()
    for row in rows:
        sid = row["sample_id"]
        if sid in sample_ids:
            errors.append(f"重复 sample_id: {sid}")
        sample_ids.add(sid)
        if row["category"] not in ALLOWED_CATEGORIES:
            errors.append(f"{sid}: category 非法")
        if row["question_type"] not in ALLOWED_TYPES:
            errors.append(f"{sid}: question_type 非法")
        if row["review_status"] not in {"pending", "approved"}:
            errors.append(f"{sid}: review_status 非法")
        refs = row["reference_parent_ids"]
        if row["answerable"] and (not refs or not row["ground_truth"]):
            errors.append(f"{sid}: 可回答题必须有参考父块和 ground_truth")
        if not row["answerable"] and refs:
            errors.append(f"{sid}: 不可回答题不得有参考父块")
        if len(row["reference_document_ids"]) != len(row["reference_version_ids"]):
            errors.append(f"{sid}: 文档/版本引用数量不一致")
    return errors


def dataset_hash(rows: list[dict[str, Any]]) -> str:
    canonical = "\n".join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for row in rows)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def check_leakage(dev: list[dict[str, Any]], test: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    if {row["sample_id"] for row in dev} & {row["sample_id"] for row in test}:
        errors.append("dev/test 存在 sample_id 重叠")
    dev_questions = {row["question"].strip().casefold() for row in dev}
    test_questions = {row["question"].strip().casefold() for row in test}
    if dev_questions & test_questions:
        errors.append("dev/test 存在规范化问题重复")
    return errors
