import json
import math
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest

pytestmark = pytest.mark.integration

QUERY = "STFT 短时傅里叶变换的 Hann 窗如何影响频谱泄漏？"
SECOND_QUERY = "三和弦第一转位以三音作为最低音。"


def embed(settings, client, text, *, timeout=90.0):
    payload = {"model": settings.ollama_embed_model, "input": text, "truncate": False}
    return client.post("/api/embed", json=payload, timeout=timeout)


def vectors_from(response, expected, dimension):
    response.raise_for_status()
    vectors = response.json()["embeddings"]
    assert len(vectors) == expected
    for vector in vectors:
        assert len(vector) == dimension
        assert all(math.isfinite(component) for component in vector)
        assert math.hypot(*vector) == pytest.approx(1.0, abs=1e-4)
    return vectors


def test_a01_ollama_embedding(settings, ollama_enabled):
    with httpx.Client(base_url=settings.ollama_base_url, trust_env=False, timeout=10) as client:
        version = client.get("/api/version").raise_for_status().json()["version"]
        tagged = client.get("/api/tags").raise_for_status().json()["models"]
        model = next(model for model in tagged if model["name"] == settings.ollama_embed_model)
        assert model["digest"] == settings.ollama_model_digest
        assert not model.get("remote_model") and not model.get("remote_host")
        before = client.get("/api/ps").raise_for_status().json()["models"]
        cold = all(model["name"] != settings.ollama_embed_model for model in before)

        start = perf_counter()
        batch = embed(settings, client, [QUERY, SECOND_QUERY])
        batch_ms = round((perf_counter() - start) * 1000, 2)
        batch_vectors = vectors_from(batch, 2, settings.embedding_dim)
        assert batch.json()["model"] == settings.ollama_embed_model

        now = client.get("/api/ps").raise_for_status().json()["models"]
        active = next(model for model in now if model["name"] == settings.ollama_embed_model)
        show = client.post("/api/show", json={"model": settings.ollama_embed_model}).raise_for_status()
        metadata = show.json()["model_info"]
        context_metadata = next(value for key, value in metadata.items() if key.endswith(".context_length"))
        assert "embedding" in show.json()["capabilities"]
        assert active["context_length"] > 0

        # 用真实请求制造读超时，只重试一次，并验证重试返回同一输入的向量。
        with pytest.raises(httpx.ReadTimeout):
            embed(settings, client, SECOND_QUERY, timeout=httpx.Timeout(2, read=0.000001))
        start = perf_counter()
        single = embed(settings, client, SECOND_QUERY, timeout=30)
        retry_ms = round((perf_counter() - start) * 1000, 2)
        [single_vector] = vectors_from(single, 1, settings.embedding_dim)
        assert single_vector == pytest.approx(batch_vectors[1], abs=1e-5)

        long_text = "短时傅里叶变换与和弦转位。" * 1450
        refusal = embed(settings, client, long_text, timeout=30)
        assert refusal.status_code == 400
        assert "context length" in refusal.json()["error"].lower()

    print(json.dumps({
        "server": version,
        "tag": settings.ollama_embed_model,
        "digest": model["digest"],
        "shape": [len(batch_vectors), len(batch_vectors[0])],
        "norms": [round(math.hypot(*vector), 9) for vector in batch_vectors],
        "cold_observed": cold,
        "batch_wall_ms": batch_ms,
        "server_load_ms": round(batch.json()["load_duration"] / 1e6, 2),
        "timeout": "ReadTimeout",
        "retry_http": single.status_code,
        "retry_wall_ms": retry_ms,
        "metadata_context": context_metadata,
        "runner_context": active["context_length"],
        "runner_vram_bytes": active["size_vram"],
        "oversize_chars": len(long_text),
        "oversize_http": refusal.status_code,
    }, ensure_ascii=False))
    assert cold, "本轮启动前模型已驻留，冷启动须等待模型自然卸载后单独复测"


def test_a02_milvus_hybrid(settings, milvus_enabled):
    from pymilvus import AnnSearchRequest, DataType, Function, FunctionType, MilvusClient, RRFRanker

    endpoint = urlsplit(settings.milvus_uri)
    assert endpoint.hostname in {"127.0.0.1", "::1", "localhost"}
    assert endpoint.port is not None and endpoint.port != 19530, "使用已核验的 AudioMind 专属端口"

    rows = [
        {"id": "window", "category": "audio_dsp", "document_version": 2,
         "search_text": "STFT 短时傅里叶变换用 Hann 窗分析非平稳信号，Hann 窗可减轻频谱泄漏。"},
        {"id": "fft", "category": "audio_dsp", "document_version": 2,
         "search_text": "FFT 是计算离散傅里叶变换的快速算法，频谱幅度可以用 dB 表示。"},
        {"id": "old", "category": "audio_dsp", "document_version": 1,
         "search_text": "STFT 的 Hann 窗影响频谱泄漏，STFT 逐帧进行 FFT。"},
        {"id": "theory", "category": "music_theory", "document_version": 2,
         "search_text": "C# 是升 C，第一转位以和弦三音为低音。"},
    ]
    with httpx.Client(base_url=settings.ollama_base_url, trust_env=False) as model_client:
        payload = [item["search_text"] for item in rows] + [QUERY]
        dense_vectors = vectors_from(embed(settings, model_client, payload), len(payload), settings.embedding_dim)
    for row, vector in zip(rows, dense_vectors[:-1], strict=True):
        row["dense_vector"] = vector

    client_kwargs = {"uri": settings.milvus_uri, "timeout": 10}
    if settings.milvus_token.get_secret_value():
        client_kwargs["token"] = settings.milvus_token.get_secret_value()
    client = MilvusClient(**client_kwargs)
    collection = f"audiomind_phase01_{uuid4().hex}"
    analyzer = {"type": "chinese"}
    created = False
    try:
        samples = ["短时傅里叶变换和频谱泄漏", "STFT、FFT、dB、C#", "C#", "C"]
        token_groups = client.run_analyzer(samples, analyzer_params=analyzer, timeout=10)
        normalized = [{str(token).lower() for token in group} for group in token_groups]
        print("分析器输出:", json.dumps(token_groups, ensure_ascii=False))

        schema = client.create_schema(auto_id=False, enable_dynamic_field=False)
        schema.add_field("id", DataType.VARCHAR, is_primary=True, max_length=40)
        schema.add_field("category", DataType.VARCHAR, max_length=32)
        schema.add_field("document_version", DataType.INT64)
        schema.add_field("search_text", DataType.VARCHAR, max_length=1024, enable_analyzer=True, analyzer_params=analyzer)
        schema.add_field("dense_vector", DataType.FLOAT_VECTOR, dim=settings.embedding_dim)
        schema.add_field("sparse_vector", DataType.SPARSE_FLOAT_VECTOR)
        schema.add_function(Function(
            name="phase01_bm25", function_type=FunctionType.BM25,
            input_field_names=["search_text"], output_field_names=["sparse_vector"],
        ))
        indexes = client.prepare_index_params()
        indexes.add_index(field_name="dense_vector", index_type="FLAT", metric_type="COSINE")
        indexes.add_index(
            field_name="sparse_vector", index_type="SPARSE_INVERTED_INDEX", metric_type="BM25",
            params={"inverted_index_algo": "DAAT_MAXSCORE"},
        )
        client.create_collection(collection, schema=schema, index_params=indexes, consistency_level="Strong", timeout=60)
        created = True
        assert client.insert(collection, rows, timeout=30)["insert_count"] == len(rows)

        allowed = 'category == "audio_dsp" and document_version == 2'
        fields = ["category", "document_version"]
        dense_params = {"metric_type": "COSINE", "params": {}}
        bm25_params = {"metric_type": "BM25", "params": {}}
        dense_data = [dense_vectors[-1]]
        dense = client.search(collection, dense_data, anns_field="dense_vector", filter=allowed,
                              limit=3, output_fields=fields, search_params=dense_params, timeout=20)[0]
        sparse = client.search(collection, [QUERY], anns_field="sparse_vector", filter=allowed,
                               limit=3, output_fields=fields, search_params=bm25_params, timeout=20)[0]
        requests = [
            AnnSearchRequest(dense_data, "dense_vector", dense_params, 3, filter=allowed),
            AnnSearchRequest([QUERY], "sparse_vector", bm25_params, 3, filter=allowed),
        ]
        hybrid = client.hybrid_search(collection, requests, RRFRanker(k=60),
                                      limit=4, output_fields=fields, timeout=20)[0]
        assert dense and sparse and hybrid
        assert {hit["id"] for hit in dense} == {"window", "fft"}
        scores = {}
        for branch in (dense, sparse):
            for rank, hit in enumerate(branch, start=1):
                assert hit["entity"] == {"category": "audio_dsp", "document_version": 2}
                scores[hit["id"]] = scores.get(hit["id"], 0.0) + 1 / (60 + rank)
        assert {hit["id"] for hit in hybrid} == scores.keys()
        assert [hit["distance"] for hit in hybrid] == pytest.approx(sorted(scores.values(), reverse=True))
        for hit in hybrid:
            assert hit["distance"] == pytest.approx(scores[hit["id"]])
        print("Dense/BM25/RRF:", json.dumps([[hit["id"] for hit in dense],
              [hit["id"] for hit in sparse], [(hit["id"], hit["distance"]) for hit in hybrid]]))

        assert client.delete(collection, ids=["window"], timeout=15)["delete_count"] == 1
        result = client.query(collection, filter='id == "window"', output_fields=["id"], timeout=15)
        assert result == []
        assert client.query(collection, filter='id == "fft"', output_fields=["id"], timeout=15) == [{"id": "fft"}]
        for field, data, params in (("dense_vector", dense_data, dense_params), ("sparse_vector", [QUERY], bm25_params)):
            hits = client.search(collection, data, anns_field=field, filter=allowed, search_params=params, timeout=15)[0]
            assert all(hit["id"] != "window" for hit in hits)
        print("定向删除 window 后无残留，fft 保留")
        assert normalized[0] and samples[0] not in normalized[0]
        assert {"stft", "fft", "db"} <= normalized[1]
        assert normalized[2] and normalized[2] != normalized[3], "分词将 C# 与 C 混同"
    finally:
        try:
            if created:
                client.drop_collection(collection, timeout=15)
        finally:
            client.close()
