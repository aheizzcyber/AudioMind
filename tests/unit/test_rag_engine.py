from backend.app.rag_engine import Reranker, LLMAdapter, RAGEngine
from backend.app.settings import Settings

def test_openai_aliases_are_supported(monkeypatch):
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://example.invalid/v1')
    monkeypatch.setenv('OPENAI_API_KEY', 'test-only')
    monkeypatch.setenv('LLM_MODEL', 'qwen4-max')
    s = Settings(_env_file=None)
    assert s.llm_base_url.endswith('/v1')
    assert s.llm_api_key.get_secret_value() == 'test-only'

def test_reranker_explicit_degraded():
    ranked, ok, reason = Reranker().rank('q', [{'child_chunk_id':'1'},{'child_chunk_id':'2'}], 1)
    assert ranked[0]['child_chunk_id'] == '1'
    assert ok is False and reason == 'RERANKER_NOT_AVAILABLE'

def test_llm_missing_credentials_fails_closed():
    s = Settings(_env_file=None, llm_base_url='', llm_model='', llm_api_key='')
    try:
        LLMAdapter(s).complete([{'role':'user','content':'q'}], source_id='synthetic_test')
    except RuntimeError as exc:
        assert str(exc) == 'EXTERNAL_LLM_SOURCE_NOT_ALLOWED'
    else:
        raise AssertionError('missing LLM credentials must not fabricate an answer')

def test_external_source_gate_blocks_real_source():
    s = Settings(_env_file=None, llm_base_url='https://example.invalid', llm_model='qwen4-max', llm_api_key='x', llm_allowed_sources='synthetic_test')
    try:
        LLMAdapter(s).complete([{'role':'user','content':'real corpus'}], source_id='SRC001')
    except RuntimeError as exc:
        assert str(exc) == 'EXTERNAL_LLM_SOURCE_NOT_ALLOWED'
    else:
        raise AssertionError('unauthorized source must be blocked before HTTP')

def test_run_strategy_marks_unavailable_enhancement(monkeypatch):
    engine = RAGEngine(Settings())
    monkeypatch.setattr(engine, 'retrieve', lambda *args, **kwargs: [])
    result = engine.run('问题', strategy='hyde')
    assert result['degraded'] is True
    assert result['degraded_reason'] == 'EXTERNAL_LLM_SOURCE_NOT_ALLOWED'
    assert result['contexts'] == []
