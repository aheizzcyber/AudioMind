"""RAGAS 合成数据适配入口；真实语料 Judge 授权尚未获批，不能从调用参数放行。"""
from __future__ import annotations
from typing import Any

SYNTHETIC_ROWS = ({'user_input':'为什么 STFT 使用 Hann 窗？',
                   'response':'Hann 窗有助于降低频谱泄漏。',
                   'reference':'Hann 窗有助于降低频谱泄漏。',
                   'retrieved_contexts':['本条为测试专用原创说明：Hann 窗有助于降低频谱泄漏。']},)
METRICS = ('context_precision', 'context_recall', 'faithfulness', 'answer_relevancy')

def evaluate_synthetic(*, llm: Any, embeddings: Any) -> dict:
    """只接受显式 Judge/Embedding，禁止 RAGAS 自动选择外部默认模型。"""
    if llm is None or embeddings is None:
        return {'status':'NOT_RUN','reason':'JUDGE_OR_EMBEDDINGS_UNAVAILABLE','metrics':dict.fromkeys(METRICS)}
    try:
        from ragas import EvaluationDataset, evaluate
        from ragas.metrics import context_precision, context_recall, faithfulness, answer_relevancy
    except ImportError:
        return {'status':'NOT_RUN','reason':'RAGAS_DEPENDENCY_UNAVAILABLE','metrics':dict.fromkeys(METRICS)}
    dataset = EvaluationDataset.from_list([dict(row) for row in SYNTHETIC_ROWS])
    result = evaluate(dataset, metrics=[context_precision,context_recall,faithfulness,answer_relevancy],
                      llm=llm, embeddings=embeddings, raise_exceptions=True, show_progress=False)
    return {'status':'PASS','scope':'synthetic_only','scores':result.to_pandas().to_dict(orient='records')}

def evaluate_real(*args, **kwargs):
    raise PermissionError('RAGAS_JUDGE_EXTERNAL_AUTHORIZATION_REQUIRED')
