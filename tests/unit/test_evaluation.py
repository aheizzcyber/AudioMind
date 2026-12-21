from pathlib import Path

from backend.evaluation.dataset import check_leakage, load_jsonl, validate_split
from backend.evaluation.metrics import citation_accuracy, latency_metrics, retrieval_metrics
from backend.evaluation.judge import evaluate_real, evaluate_synthetic
import pytest


def test_phase09_dataset_is_valid_and_disjoint():
    if not any(Path("data/evaluation", f).exists() for f in ("dev.jsonl", "test.jsonl")):
        pytest.skip("Private evaluation splits are not distributed")
    dev = load_jsonl(Path("data/evaluation/dev.jsonl"))
    test = load_jsonl(Path("data/evaluation/test.jsonl"))
    assert len(dev) == 15
    assert len(test) == 35
    assert validate_split(dev, "dev") == []
    assert validate_split(test, "test") == []
    assert check_leakage(dev, test) == []


def test_engineering_retrieval_metrics():
    rows = [
        {"answerable": True, "reference_parent_ids": ["p1", "p2"], "retrieved_parent_ids": ["p3", "p2"]},
        {"answerable": True, "reference_parent_ids": ["p4"], "retrieved_parent_ids": ["p4"]},
        {"answerable": False, "reference_parent_ids": [], "retrieved_parent_ids": ["p5"]},
    ]
    result = retrieval_metrics(rows, k=2)
    assert result["hit_rate_at_k"] == 1.0
    assert result["recall_at_k"] == 0.75
    assert result["mrr_at_k"] == 0.75


def test_mrr_first_relevant_deduplicates_and_excludes_not_run():
    rows = [{'answerable':True,'reference_parent_ids':['b','a'],'retrieved_parent_ids':['x','x','a','b']},
            {'status':'NOT_RUN','answerable':True,'reference_parent_ids':['z']}]
    result = retrieval_metrics(rows,k=3)
    assert result['mrr_at_k'] == 0.5
    assert result['recall_at_k'] == 1
    assert result['sample_count'] == 1


def test_judge_missing_dependencies_never_produces_zero_scores():
    result = evaluate_synthetic(llm=None, embeddings=None)
    assert result['status'] == 'NOT_RUN'
    assert all(value is None for value in result['metrics'].values())
    with pytest.raises(PermissionError):
        evaluate_real(external_llm_allowed=True)


def test_synthetic_judge_input_contract(monkeypatch):
    import sys
    from types import SimpleNamespace
    from backend.evaluation.judge import SYNTHETIC_ROWS
    captured = []
    def fake_evaluate(dataset, **kwargs):
        captured.append((dataset,kwargs))
        return SimpleNamespace(to_pandas=lambda:SimpleNamespace(to_dict=lambda **kw:[]))
    monkeypatch.setitem(sys.modules,'ragas',SimpleNamespace(EvaluationDataset=SimpleNamespace(from_list=lambda x:x),evaluate=fake_evaluate))
    monkeypatch.setitem(sys.modules,'ragas.metrics',SimpleNamespace(**{k:k for k in ('context_precision','context_recall','faithfulness','answer_relevancy')}))
    result=evaluate_synthetic(llm=object(),embeddings=object())
    assert captured[0][0] == list(SYNTHETIC_ROWS)
    assert len(captured[0][1]['metrics']) == 4
    assert result['scope']=='synthetic_only'


def test_citation_and_latency_metrics():
    rows = [{"reference_document_ids": ["d1"], "retrieved_parent_ids": ["p1"], "citations": [{"document_id": "d1", "parent_chunk_id": "p1"}], "latency_ms": 10}, {"reference_document_ids": ["d2"], "retrieved_parent_ids": ["p2"], "citations": [{"document_id": "d9", "parent_chunk_id": "p2"}], "latency_ms": 30}]
    assert citation_accuracy(rows) == {"value": 0.5, "checked": 2}
    assert latency_metrics(rows)["p50_ms"] == 10
    assert latency_metrics(rows)["p95_ms"] == 30
