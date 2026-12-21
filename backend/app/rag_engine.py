"""Phase 05 RAG 核心：检索、策略增强、父块上下文、引用和可观测追踪。"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
import threading
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
import pymysql
from pymilvus import AnnSearchRequest, MilvusClient, RRFRanker

from .indexing import embed_batch
from .settings import Settings
from .llm_policy import LLMError, authorize, verify_payload
from .authorized_context import messages_for

LOG = logging.getLogger(__name__)


def validate_citations(answer: str, contexts: list[dict], citations: list[dict]) -> None:
    """校验数字引用必须绑定实际父块与精确版本，不能相信模型自行编造来源。"""
    refs = {int(value) for value in re.findall(r'\[(\d+)\]', answer)}
    if any(ref < 1 or ref > len(contexts) for ref in refs):
        raise LLMError('LLM_PROVIDER_ERROR')
    for ref in refs:
        context = contexts[ref - 1]
        if any(not context.get(k) for k in ('document_id', 'version_id', 'parent_id')):
            raise LLMError('LLM_PROVIDER_ERROR')
        if not any(all(citation.get(k) == context.get(k) for k in ('document_id', 'version_id'))
                   and citation.get('parent_chunk_id') == context.get('parent_id') for citation in citations):
            raise LLMError('LLM_PROVIDER_ERROR')

Strategy = Literal["direct", "hyde", "subquery", "step_back"]


@dataclass
class RetrievalTrace:
    trace_id: str
    question: str
    strategy: str
    dense_hits: int = 0
    sparse_hits: int = 0
    rrf_hits: int = 0
    parent_candidates: int = 0
    reranked: bool = False
    degraded: bool = False
    degraded_reason: str | None = None
    timings_ms: dict[str, float] = field(default_factory=dict)


class Reranker:
    """CPU 精排接口；仅加载本地已核验模型，不自动联网下载。"""
    _cache: dict = {}
    _lock = threading.Lock()

    def __init__(self, model_name: str = "BAAI/bge-reranker-base", model_path: str = ""):
        self.model_name = model_name
        self.model_path = model_path
        self.available = False
        self._tokenizer = None
        self._model = None
        self.load_ms = 0.0
        self.failure_code = None
        self._attempted = False

    def _load(self):
        if self._attempted:
            return
        self._attempted = True
        model_path = self.model_path
        if model_path:
            try:
                from transformers import AutoTokenizer, AutoModelForSequenceClassification
                import torch
                started = time.perf_counter()
                with self._lock:
                    if model_path not in self._cache:
                        # Windows 加载峰值含权重和激活；低内存时保留检索降级路径。
                        import os
                        if os.name == 'nt':
                            import ctypes
                            class MemoryStatus(ctypes.Structure):
                                _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [(name, ctypes.c_ulonglong) for name in ('total', 'available', 'page_total', 'page_available', 'virtual_total', 'virtual_available', 'extended')]
                            memory = MemoryStatus(); memory.length = ctypes.sizeof(memory)
                            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)) or memory.available < 3 * 1024**3:
                                self.failure_code = 'INSUFFICIENT_MEMORY'
                                return
                        torch.set_num_threads(2)
                        tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
                        model = AutoModelForSequenceClassification.from_pretrained(model_path, local_files_only=True).to("cpu").eval()
                        self._cache[model_path] = (tokenizer, model)
                    self._tokenizer, self._model = self._cache[model_path]
                self.load_ms = round((time.perf_counter() - started) * 1000, 2)
                self.available = True
            except Exception as exc:
                self.failure_code = type(exc).__name__
                self.available = False

    def rank(self, question: str, candidates: list[dict[str, Any]], top_k: int) -> tuple[list[dict[str, Any]], bool, str | None]:
        self._load()
        if not self.available:
            return candidates[:top_k], False, "RERANKER_INSUFFICIENT_MEMORY" if self.failure_code == 'INSUFFICIENT_MEMORY' else "RERANKER_NOT_AVAILABLE"
        try:
            import torch
            pairs = [(question, str(c.get("content", ""))) for c in candidates]
            scores = []
            for offset in range(0, len(pairs), 1):
                batch = pairs[offset:offset + 1]
                encoded = self._tokenizer([p[0] for p in batch], [p[1] for p in batch], padding=True, truncation=True, max_length=512, return_tensors="pt")
                with torch.inference_mode(): scores.extend(self._model(**encoded).logits.reshape(-1).tolist())
            scored = []
            for score, candidate in zip(scores, candidates):
                item = dict(candidate)
                item["rerank_score"] = float(score)
                scored.append((float(score), item))
            ranked = [c for _, c in sorted(scored, key=lambda x: x[0], reverse=True)]
            return ranked[:top_k], True, None
        except Exception:
            return candidates[:top_k], False, "RERANKER_INFERENCE_FAILED"


class LLMAdapter:
    """OpenAI-compatible HTTP adapter；凭证只从配置读取，不写入日志。"""
    def __init__(self, settings: Settings):
        self.settings = settings
        self.base_url = getattr(settings, "llm_base_url", "").rstrip("/")
        self.api_key = getattr(settings, "llm_api_key", "").get_secret_value() if hasattr(getattr(settings, "llm_api_key", None), "get_secret_value") else str(getattr(settings, "llm_api_key", ""))
        self.model = getattr(settings, "llm_model", "")
        self.timeout = getattr(settings, "llm_timeout", 60)
        self.last_usage: dict[str, Any] | None = None
        self.last_contexts: list[dict] = []
        self.allowed_sources = getattr(settings, "llm_allowed_sources", "synthetic_test")

    def complete(self, messages: list[dict[str, str]], *, temperature: float = 0.1, max_tokens: int = 800, contexts: list[dict] | None = None, purpose: str = "rag_answer", source_id: str | None = None) -> str:
        # source_id 仅为旧调用的兼容参数，绝不能替代逐上下文授权。
        try:
            views = authorize(self.settings, contexts or [], purpose)
            if len(messages) > 1 or (messages and (set(messages[0]) != {'role','content'} or messages[0]['role'] != 'user' or not isinstance(messages[0]['content'],str))):
                raise LLMError('EXTERNAL_LLM_SOURCE_NOT_ALLOWED')
            question = messages[0]['content'] if messages else ''
            body=json.dumps({'model':self.model,'messages':messages_for(question,views,purpose),'temperature':temperature,'max_tokens':max_tokens},ensure_ascii=False,allow_nan=False).encode('utf-8')
            self.last_contexts = verify_payload(self.settings,body,contexts or [],question,purpose)
        except LLMError:
            LOG.warning("llm_request_blocked code=EXTERNAL_LLM_SOURCE_NOT_ALLOWED context_count=%d", len(contexts or []))
            raise
        if not self.base_url or not self.api_key or not self.model:
            raise LLMError("LLM_PROVIDER_ERROR")
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        try:
            r = httpx.post(f"{self.base_url}/chat/completions", headers=headers, content=body, timeout=self.timeout, trust_env=False)
            r.raise_for_status()
            data = r.json()
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError()
            self.last_usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
            return content
        except httpx.TimeoutException:
            code = 'LLM_TIMEOUT'
        except httpx.HTTPStatusError as exc:
            code = 'LLM_AUTH_FAILED' if exc.response.status_code in (401, 403) else ('LLM_RATE_LIMITED' if exc.response.status_code == 429 else 'LLM_PROVIDER_ERROR')
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            code = 'LLM_PROVIDER_ERROR'
        LOG.warning('llm_request_failed code=%s', code)
        raise LLMError(code) from None


class RAGEngine:
    @staticmethod
    def answer_audio(question: str, analysis: dict[str, Any]) -> dict[str, Any]:
        """私有会话只消耗已保存的数值证据，不进入向量检索或生成适配器。"""
        stats = analysis["statistics"]
        rate = analysis["preprocess"]["actual_sample_rate"]
        stft, params = analysis["stft"], analysis["params"]
        peak = stats["peak_frequency_hz"]
        peak_text = f"{peak:.2f} Hz（最强 FFT 栅格）" if peak is not None else "空值（分析信号静音）"
        detail = (
            f"这段音频长 {analysis['original_info']['duration_seconds']:.3f} 秒。"
            f"单声道分析采样率为 {rate} Hz，RMS 为 {stats['rms']:.5f}，"
            f"峰值振幅为 {stats['peak_amplitude']:.5f}，主峰频率为 {peak_text}。"
        )
        query = question.casefold()
        if any(term in query for term in ("bpm", "调性", "和弦", "速度", "节奏", "音符", "识别", "key")):
            explanation = "这次分析的波形和频谱不足以确认节拍、调性、和弦或音符。"
        elif any(term in query for term in ("mel", "梅尔")):
            explanation = (
                f"Mel 图将线性功率谱汇总到 {params['n_mels']} 个 HTK Mel 滤波器。"
                "颜色表示相对这张图峰值功率的 dB。"
            )
        else:
            explanation = (
                f"STFT 使用 {params['win_length']} 点 Hann 窗与 {params['n_fft']} 点 FFT。"
                f"频率栅格为 {stft['frequency_step_hz']:.3f} Hz，"
                f"相邻帧相隔 {1000 * stft['hop_seconds']:.3f} 毫秒。"
                "最强频率栅格只能描述这次计算中的能量分布。"
            )
        return {"answer": f"{detail}\n\n{explanation}", "answer_type": "audio_analysis",
                "citations": [], "trace_id": str(uuid.uuid4()), "degraded": False,
                "degraded_reason": None, "analysis_id": analysis["analysis_id"]}

    def __init__(self, settings: Settings | None = None, *, reranker: Reranker | None = None):
        self.settings = settings or Settings()
        self.reranker = reranker or Reranker(model_path=getattr(self.settings, "reranker_model_path", ""))
        self.collection = self.settings.milvus_collection

    def _active_filter(self, category: str | None = None) -> str:
        # 从权威库获得激活批次与有效版本，不信任客户端或向量库自报状态。
        from .auth import db
        if category and category not in ('music_theory', 'audio_dsp', 'music_ai'):
            raise ValueError('CATEGORY_INVALID')
        with db(self.settings) as conn, conn.cursor() as cur:
            cur.execute("SELECT DISTINCT i.import_run_id,i.version_id FROM import_run_items i "
                        "JOIN import_runs r ON r.import_run_id=i.import_run_id "
                        "JOIN documents d ON d.id=i.document_id "
                        "JOIN document_versions v ON v.id=i.version_id "
                        "WHERE r.status='candidate_active' AND i.status='candidate_active' "
                        "AND d.deleted_at IS NULL AND v.review_status<>'rejected' "
                        "AND (d.active_version_id=i.version_id OR (d.active_version_id IS NULL AND v.review_status='pending' "
                        "AND NOT EXISTS (SELECT 1 FROM document_versions newer "
                        "JOIN import_run_items ni ON ni.version_id=newer.id "
                        "JOIN import_runs nr ON nr.import_run_id=ni.import_run_id "
                        "WHERE newer.document_id=d.id AND newer.version>v.version "
                        "AND newer.review_status='pending' AND ni.status='candidate_active' AND nr.status='candidate_active'))) "
                        "AND (%s IS NULL OR d.category=%s)", (category, category))
            rows = cur.fetchall()
        # 仅由数据库产生的完整 ID 构造表达式；空集合不能退回全库检索。
        return '(' + ' or '.join('(import_run_id == ' + json.dumps(r['import_run_id']) + ' and version_id == ' + json.dumps(r['version_id']) + ')' for r in rows) + ')' if rows else 'import_run_id == "__no_active_run__"'

    def _client(self) -> MilvusClient:
        return MilvusClient(uri=self.settings.milvus_uri, token=self.settings.milvus_token.get_secret_value(), timeout=60)

    def _metadata(self, hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """现有 Milvus 无来源字段，通过文档/版本联合键从 MySQL 补全，不迁移索引。"""
        if not hits:
            return []
        versions = list({h['version_id'] for h in hits})
        connection = pymysql.connect(host=self.settings.mysql_host, port=self.settings.mysql_port, user=self.settings.mysql_user, password=self.settings.mysql_password.get_secret_value(), database=self.settings.mysql_database, cursorclass=pymysql.cursors.DictCursor)
        try:
            with connection.cursor() as cur:
                cur.execute('SELECT d.id AS document_id,d.source_id,v.id AS version_id,v.license,v.translation_meta,v.content_hash,v.title,v.source_url FROM documents d JOIN document_versions v ON v.document_id=d.id WHERE v.id IN (' + ','.join(['%s'] * len(versions)) + ')', versions)
                rows = cur.fetchall()
        finally:
            connection.close()
        # 当前数据库没有 translation_origin 列；只用精确版本绑定的受控导入清单补齐。
        manifest = Path(__file__).resolve().parents[2] / 'cloud_ingestion_manifest.jsonl'
        originals = {}
        if manifest.exists():
            originals = {(r['document_id'], r['version_id']): r for r in (json.loads(line) for line in manifest.read_text(encoding='utf-8').splitlines() if line.strip())}
        by_key = {}
        for row in rows:
            key = (row['document_id'], row['version_id'])
            origin = originals.get(key, {})
            tm = row.pop('translation_meta', None)
            tm = json.loads(tm) if isinstance(tm, str) else tm
            row['translation_origin'] = (tm or {}).get('translation_origin')
            if origin.get('source_id') == row['source_id'] and origin.get('license') == row['license']:
                row['translation_origin'] = origin.get('translation_origin') or row['translation_origin']
                row['attribution'] = origin.get('attribution')
                row['license_url'] = origin.get('license_url')
            by_key[key] = row
        return [dict(h, **{k: v for k, v in by_key[(h['document_id'], h['version_id'])].items() if k not in ('document_id', 'version_id')}) for h in hits if (h['document_id'], h['version_id']) in by_key]

    def retrieve(self, question: str, *, category: str | None = None, version_id: str | None = None,
                 top_k: int = 20, trace: RetrievalTrace | None = None,
                 method: Literal["hybrid", "dense", "bm25"] = "hybrid") -> list[dict[str, Any]]:
        """执行指定检索分支；评估消融实验复用同一过滤、父块和元数据绑定。"""
        if method not in ("hybrid", "dense", "bm25"):
            raise ValueError("METHOD_INVALID")
        trace = trace or RetrievalTrace(str(uuid.uuid4()), question, "direct")
        start = time.perf_counter(); vector = embed_batch(self.settings.ollama_base_url, self.settings.ollama_embed_model, [question], dimension=self.settings.embedding_dim, truncate=False)[0]; trace.timings_ms["embed"] = round((time.perf_counter() - start) * 1000, 2)
        client = self._client(); flt = self._active_filter(category)
        if version_id: flt += f' and version_id == "{version_id}"'
        dense_params = {"metric_type": "COSINE", "params": {}}; sparse_params = {"metric_type": "BM25", "params": {}}
        fields = ["child_chunk_id","parent_chunk_id","document_id","version_id","section_path","content","import_run_id"]
        dense: list[Any] = []; sparse: list[Any] = []; hybrid: list[Any] = []
        if method in ("hybrid", "dense"):
            start = time.perf_counter(); dense = client.search(self.collection, [vector], anns_field="dense_vector", filter=flt, limit=top_k, output_fields=fields, search_params=dense_params, timeout=60)[0]; trace.timings_ms["dense"] = round((time.perf_counter() - start) * 1000, 2)
            trace.dense_hits = len(dense)
        if method in ("hybrid", "bm25"):
            start = time.perf_counter(); sparse = client.search(self.collection, [question], anns_field="sparse_vector", filter=flt, limit=top_k, output_fields=fields, search_params=sparse_params, timeout=60)[0]; trace.timings_ms["bm25"] = round((time.perf_counter() - start) * 1000, 2)
            trace.sparse_hits = len(sparse)
        if method == "hybrid":
            start = time.perf_counter(); hybrid = client.hybrid_search(self.collection, [AnnSearchRequest([vector], "dense_vector", dense_params, top_k, filter=flt), AnnSearchRequest([question], "sparse_vector", sparse_params, top_k, filter=flt)], RRFRanker(k=60), limit=top_k, output_fields=fields, timeout=60)[0]; trace.timings_ms["rrf"] = round((time.perf_counter() - start) * 1000, 2); trace.rrf_hits = len(hybrid)
        client.close()
        # Dense/BM25 分支与融合结果均在离开适配层前绑定同一份权威来源。
        selected = dense if method == "dense" else sparse if method == "bm25" else hybrid
        return self._metadata([dict(h.get("entity", {}), score=h.get("distance", h.get("score"))) for h in selected])

    def context(self, hits: list[dict[str, Any]], *, top_k_parents: int = 5, trace: RetrievalTrace | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        trace = trace or RetrievalTrace(str(uuid.uuid4()), "", "direct")
        parent_ids = list(dict.fromkeys(str(h["parent_chunk_id"]) for h in hits if h.get("parent_chunk_id")))[:top_k_parents]
        if not parent_ids: return [], []
        db = pymysql.connect(host=self.settings.mysql_host, port=self.settings.mysql_port, user=self.settings.mysql_user, password=self.settings.mysql_password.get_secret_value(), database=self.settings.mysql_database, cursorclass=pymysql.cursors.DictCursor)
        try:
            marks = ",".join(["%s"] * len(parent_ids)); cur = db.cursor(); cur.execute(f"SELECT id,document_id,version_id,content,section_path,source_locator,char_start,char_end FROM parent_chunks WHERE id IN ({marks})", parent_ids); parents = cur.fetchall()
        finally: db.close()
        by_id = {str(p["id"]): p for p in parents}; contexts=[]; citations=[]
        for h in hits:
            p=by_id.get(str(h.get("parent_chunk_id")))
            if not p or (p['document_id'], p['version_id']) != (h.get('document_id'), h.get('version_id')) or any(x["parent_id"] == p["id"] for x in contexts): continue
            source = {k: h.get(k) for k in ('source_id', 'translation_origin', 'license', 'content_hash', 'attribution', 'license_url', 'title', 'source_url')}
            source.update(external_llm_allowed=False, approved_provider=None, approved_endpoint=None, approved_purpose=None)
            contexts.append({**source, "parent_id": p["id"], "document_id": p["document_id"], "version_id": p["version_id"], "section_path": p["section_path"], "content": p["content"], 'char_start':p.get('char_start'), 'char_end':p.get('char_end')})
            citations.append({**source, "citation_id": str(uuid.uuid4()), "document_id": p["document_id"], "version_id": p["version_id"], "parent_chunk_id": p["id"], "child_chunk_id": h.get("child_chunk_id"), "section_path": p["section_path"], "excerpt": h.get("content", "")[:500], "source_locator": p.get("source_locator")})
        trace.parent_candidates = len(contexts); return contexts, citations

    def run(self, question: str, *, strategy: Strategy = "direct", category: str | None = None,
            top_k: int = 20, method: Literal["hybrid", "dense", "bm25"] = "hybrid") -> dict[str, Any]:
        trace = RetrievalTrace(str(uuid.uuid4()), question, strategy); queries=[question]; degraded=None
        if strategy in ("hyde", "subquery", "step_back"):
            try:
                llm = LLMAdapter(self.settings)
                instruction = {"hyde":"生成一段仅用于检索的音乐知识假设文本。","subquery":"将问题拆解为最多三个独立检索子问题，逐行输出。","step_back":"将问题改写为一个更高层次的音乐知识背景问题。"}[strategy]
                seed_hits = self.retrieve(question, category=category, top_k=top_k, trace=trace, method=method)
                seed_contexts, _ = self.context(seed_hits, trace=trace)
                generated = llm.complete([{"role":"user","content":instruction+'\n'+question}], max_tokens=300, contexts=seed_contexts, purpose='query_transform')
                if strategy == "subquery": queries = [q.strip() for q in generated.splitlines() if q.strip()][:3] or [question]
                else: queries = [generated.strip() or question]
            except Exception as exc:
                degraded = str(exc) if isinstance(exc, LLMError) else f"{strategy.upper()}_LLM_UNAVAILABLE"; trace.degraded=True; trace.degraded_reason=degraded
        hits=[]
        for q in queries: hits.extend(self.retrieve(q, category=category, top_k=top_k, trace=trace, method=method))
        # 稳定去重后精排；模型不可用时明确 degraded，不称为精排成功。
        unique={h.get("child_chunk_id"):h for h in hits if h.get("child_chunk_id")}; ranked, ok, reason=self.reranker.rank(question,list(unique.values()),top_k); trace.reranked=ok
        if not ok: trace.degraded=True; trace.degraded_reason=trace.degraded_reason or reason
        contexts,citations=self.context(ranked,trace=trace)
        return {"trace_id":trace.trace_id,"strategy":strategy,"hits":ranked,"contexts":contexts,"citations":citations,"degraded":trace.degraded,"degraded_reason":trace.degraded_reason,"timings_ms":trace.timings_ms}

    def answer(self, question: str, *, strategy: Strategy = "direct", category: str | None = None, top_k: int = 20, source_id: str | None = None) -> dict[str, Any]:
        """以实际上下文生成答案；LLM 不可用或证据为空时拒绝编造。"""
        result = self.run(question, strategy=strategy, category=category, top_k=top_k)
        if not result["contexts"]:
            result.update(answer="未找到足够的知识库证据，无法可靠回答。", answer_type="insufficient_evidence", usage=None)
            return result
        llm = LLMAdapter(self.settings)
        try:
            answer = llm.complete([{"role":"user","content":question}], max_tokens=800, contexts=result['contexts'])
            if not answer.strip(): raise RuntimeError("LLM_EMPTY_RESPONSE")
            result['contexts'] = llm.last_contexts
            result['citations'] = [dict(next(c for c in result['citations'] if c['parent_chunk_id']==view['parent_id']), citation_id=str(uuid.uuid4()),excerpt=view['content'],char_start=view['char_start'],char_end=view['char_end'],span_sha256=view['span_sha256']) for view in llm.last_contexts]
            validate_citations(answer, result['contexts'], result['citations'])
            result.update(answer=answer, answer_type="rag", usage=llm.last_usage)
        except Exception as exc:
            code = str(exc) if isinstance(exc, LLMError) else 'LLM_PROVIDER_ERROR'
            text = '当前检索证据尚未获得外部 LLM 处理授权，已保留引用。' if code == 'EXTERNAL_LLM_SOURCE_NOT_ALLOWED' else '当前生成服务不可用，已保留检索证据但未生成未经验证的答案。'
            # 不向外部发送任何正文，按命中原始片段展示可核对的本地摘录。
            excerpts=[]
            for i,c in enumerate(result['citations'][:3]):
                if c.get('excerpt'):
                    excerpts.append(f'[{i+1}] {c.get("section_path") or "检索证据"}\n「{c["excerpt"]}」')
            result.update(answer='本地检索摘录（非生成式答案；不表示这些片段已充分回答问题）：\n\n'+'\n\n'.join(excerpts) if excerpts else text, answer_type="extractive" if excerpts else "insufficient_evidence", degraded=True, degraded_reason=code, usage=None)
        return result
