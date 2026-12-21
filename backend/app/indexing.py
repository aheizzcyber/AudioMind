"""BGE-M3/Ollama 与云端 Milvus 的可重试基础适配器。"""
from __future__ import annotations

import time
from typing import Any, Callable

import httpx


class EmbeddingError(RuntimeError):
    pass


def embed_batch(base_url: str, model: str, texts: list[str], *, dimension: int = 1024, truncate: bool = False, retries: int = 2, client: Any = None) -> list[list[float]]:
    if not texts or any(not isinstance(x, str) or not x.strip() for x in texts):
        raise ValueError("文本批次不能为空，且不允许空文本")
    own = client is None
    client = client or httpx.Client(base_url=base_url, timeout=90, trust_env=False)
    try:
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                response = client.post("/api/embed", json={"model": model, "input": texts, "truncate": truncate})
                response.raise_for_status()
                vectors = response.json().get("embeddings")
                if not isinstance(vectors, list) or len(vectors) != len(texts) or any(len(v) != dimension for v in vectors):
                    raise EmbeddingError("向量数量或维度不匹配")
                return vectors
            except (httpx.HTTPError, ValueError, EmbeddingError) as exc:
                last = exc
                if attempt < retries:
                    time.sleep(0.2 * (attempt + 1))
        raise EmbeddingError(f"向量化失败，已重试 {retries} 次: {type(last).__name__}") from last
    finally:
        if own:
            client.close()


def milvus_schema(dimension: int = 1024):
    from pymilvus import DataType, Function, FunctionType
    schema = __import__("pymilvus").MilvusClient.create_schema(auto_id=False, enable_dynamic_field=False)
    schema.add_field("chunk_id", DataType.VARCHAR, is_primary=True, max_length=64)
    for name, length in (("document_id",64),("version_id",64),("parent_id",64),("category",32),("subcategory",64),("language",16)):
        schema.add_field(name, DataType.VARCHAR, max_length=length)
    schema.add_field("document_version", DataType.INT64)
    schema.add_field("text", DataType.VARCHAR, max_length=16384)
    schema.add_field("search_text", DataType.VARCHAR, max_length=32768, enable_analyzer=True, analyzer_params={"type":"chinese"})
    schema.add_field("dense_vector", DataType.FLOAT_VECTOR, dim=dimension)
    schema.add_field("sparse_vector", DataType.SPARSE_FLOAT_VECTOR)
    schema.add_field("section_path", DataType.VARCHAR, max_length=2048)
    schema.add_field("content_hash", DataType.VARCHAR, max_length=64)
    schema.add_field("char_start", DataType.INT64); schema.add_field("char_end", DataType.INT64)
    schema.add_function(Function(name="audiomind_bm25", function_type=FunctionType.BM25, input_field_names=["search_text"], output_field_names=["sparse_vector"]))
    return schema
