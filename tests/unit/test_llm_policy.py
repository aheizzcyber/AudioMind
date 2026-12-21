"""合成授权夹具；所有 HTTP 为 mock，不代表真实供应商集成通过。"""
import json
from unittest.mock import Mock, patch

import httpx
import pytest

from backend.app.llm_policy import LLMError
from backend.app.rag_engine import LLMAdapter, RAGEngine, Reranker
from backend.app.settings import Settings


@pytest.fixture
def policy(tmp_path,monkeypatch):
    from backend.app.authorized_context import sha256
    text='Synthetic authorized prose.'
    a = dict(source_id='synthetic_test', document_id='test-a', version_id='test-v1', license='TEST-ONLY', translation_origin='native',content_hash=sha256(text),parent_id='parent-test')
    b = dict(a, document_id='test-b')
    path = tmp_path / 'policy.json'
    def save(contexts, **changes):
        grants = [dict(c, external_llm_allowed=True,attribution='Synthetic test author',license_url='https://example.invalid/license', approved_provider='dashscope', approved_endpoint='https://example.invalid/v1',approved_model='test',allowed_spans=[dict(char_start=0,char_end=len(text),sha256=sha256(text))],region_evidence=dict(verified=True,processing_region='china_mainland',workspace_id='synthetic-workspace',model='test',endpoint='https://example.invalid/v1',evidence_ref='synthetic-test-only'), approved_purpose=['rag_answer','query_transform'], **changes) for c in contexts]
        path.write_text(json.dumps({'schema_version':2,'grants':grants}), encoding='utf-8')
    save([a,b])
    settings = Settings(_env_file=None, OPENAI_BASE_URL='https://example.invalid/v1', OPENAI_API_KEY='TEST-SECRET', llm_model='test', llm_provider='dashscope', llm_policy_path=path, llm_allowed_sources='synthetic_test')
    monkeypatch.setattr('backend.app.llm_policy.load_document',lambda settings,c: dict(c,content=text,parent_start=0,parent_end=len(text),parent_content=text))
    return settings, a, b, save


def response(code=200):
    return httpx.Response(code, request=httpx.Request('POST','https://example.invalid/v1/chat/completions'), json={'choices':[{'message':{'content':'test answer [1]'}}]})


def test_all_authorized_contexts_pass(policy):
    s,a,b,_ = policy
    with patch('backend.app.rag_engine.httpx.post',return_value=response()) as http:
        assert LLMAdapter(s).complete([{'role':'user','content':'synthetic'}], contexts=[a,b]) == 'test answer [1]'
        assert http.call_count == 1


@pytest.mark.parametrize('case',['one_denied','mixed_sources','missing_source','missing_document','missing_version','missing_license','version_mismatch','license_mismatch','endpoint','provider','purpose','model','revoked','whitelist','forged_flag','duplicate','missing_policy'])
def test_denied_http_zero(policy,case):
    s,a,b,save = policy
    if case == 'one_denied': save([a])
    if case == 'mixed_sources': b['source_id']='SRC004'
    if case == 'missing_source': b.pop('source_id')
    if case == 'missing_document': b.pop('document_id')
    if case == 'missing_version': b.pop('version_id')
    if case == 'missing_license': b.pop('license')
    if case == 'version_mismatch': b['version_id']='test-v2'
    if case == 'license_mismatch': b['license']='wrong-license'
    if case == 'model':
        payload=json.loads(s.llm_policy_path.read_text()); payload['grants'][1]['approved_model']='wrong-model'; s.llm_policy_path.write_text(json.dumps(payload))
    if case in ('endpoint','provider','purpose','revoked'):
        payload=json.loads(s.llm_policy_path.read_text())
        key={'endpoint':'approved_endpoint','provider':'approved_provider','purpose':'approved_purpose','revoked':'external_llm_allowed'}[case]
        payload['grants'][1][key] = False if case == 'revoked' else 'wrong'
        s.llm_policy_path.write_text(json.dumps(payload))
    if case == 'whitelist': s.llm_allowed_sources=''
    if case == 'forged_flag': save([a]); b['external_llm_allowed']=True
    if case == 'duplicate': save([a,a,b])
    if case == 'missing_policy': s.llm_policy_path=s.llm_policy_path.parent/'missing.json'
    with patch('backend.app.rag_engine.httpx.post') as http:
        with pytest.raises(LLMError,match='^EXTERNAL_LLM_SOURCE_NOT_ALLOWED$'):
            LLMAdapter(s).complete([{'role':'user','content':'private text'}], contexts=[a,b])
        http.assert_not_called()


def test_revocation_is_reloaded_per_request(policy):
    s,a,b,save=policy; adapter=LLMAdapter(s)
    with patch('backend.app.rag_engine.httpx.post',return_value=response()) as http:
        adapter.complete([],contexts=[a]); save([])
        with pytest.raises(LLMError): adapter.complete([],contexts=[a])
        assert http.call_count == 1


@pytest.mark.parametrize('status,code',[(401,'LLM_AUTH_FAILED'),(403,'LLM_AUTH_FAILED'),(429,'LLM_RATE_LIMITED'),(500,'LLM_PROVIDER_ERROR')])
def test_provider_errors_sanitized(policy,status,code,caplog):
    s,a,_,_=policy
    with patch('backend.app.rag_engine.httpx.post',return_value=response(status)):
        with pytest.raises(LLMError,match=f'^{code}$'): LLMAdapter(s).complete([{'role':'user','content':'PRIVATE_BODY'}],contexts=[a])
    assert 'PRIVATE_BODY' not in caplog.text and 'TEST-SECRET' not in caplog.text


def test_timeout(policy):
    s,a,_,_=policy
    with patch('backend.app.rag_engine.httpx.post',side_effect=httpx.ReadTimeout('PRIVATE_BODY')):
        with pytest.raises(LLMError,match='^LLM_TIMEOUT$'): LLMAdapter(s).complete([],contexts=[a])


def test_authorized_but_missing_credentials_never_sends(policy):
    from pydantic import SecretStr
    s,a,_,_=policy
    s.llm_api_key=SecretStr('')
    with patch('backend.app.rag_engine.httpx.post') as http:
        with pytest.raises(LLMError,match='^LLM_PROVIDER_ERROR$'): LLMAdapter(s).complete([],contexts=[a])
        http.assert_not_called()


def test_rag_passes_all_contexts_and_preserves_citations(policy):
    s,a,b,save=policy; engine=RAGEngine(s,reranker=Reranker()); save([a])
    citations=[{'document_id':'test-a'}]
    contexts=[dict(a,section_path='test',content='test'),dict(b,section_path='test',content='test')]
    with patch.object(engine,'run',return_value={'contexts':contexts,'citations':citations}),patch('backend.app.rag_engine.httpx.post') as http:
        result=engine.answer('test')
    assert result['degraded_reason']=='EXTERNAL_LLM_SOURCE_NOT_ALLOWED'
    assert result['citations']==citations
    http.assert_not_called()


def test_reranker_preserves_provenance(policy):
    _,a,b,_=policy
    model=Reranker(); model.available=True; model._tokenizer=Mock(return_value={})
    import torch
    model._model=Mock(return_value=Mock(logits=torch.tensor([[0.1],[0.9]])))
    ranked,ok,_=model.rank('test',[dict(a,content='a'),dict(b,content='b')],1)
    assert ok and ranked[0]['document_id']=='test-b'
    for k in ('source_id','version_id','license','translation_origin'): assert ranked[0][k]==b[k]


def test_parent_backreference_keeps_metadata(policy):
    s,a,_,_=policy
    engine=RAGEngine(s,reranker=Reranker())
    hit=dict(a,parent_chunk_id='parent-test',child_chunk_id='child-test',content='synthetic')
    parent=dict(id='parent-test',document_id=a['document_id'],version_id=a['version_id'],content='synthetic parent',section_path='test')
    connection=Mock(); connection.cursor.return_value.fetchall.return_value=[parent]
    with patch('backend.app.rag_engine.pymysql.connect',return_value=connection):
        contexts,citations=engine.context([hit])
    for k in ('source_id','document_id','version_id','translation_origin','license'):
        assert contexts[0][k]==a[k] and citations[0][k]==a[k]
    assert contexts[0]['external_llm_allowed'] is False


def test_parent_mismatched_version_dropped(policy):
    s,a,_,_=policy; engine=RAGEngine(s,reranker=Reranker())
    connection=Mock(); connection.cursor.return_value.fetchall.return_value=[dict(id='p',document_id=a['document_id'],version_id='wrong')]
    with patch('backend.app.rag_engine.pymysql.connect',return_value=connection):
        assert engine.context([dict(a,parent_chunk_id='p')])==([],[])


def test_rest_and_sse_expose_safe_reason(policy):
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from uuid import uuid4
    s,_,_,_=policy
    result=dict(answer='blocked',answer_type='insufficient_evidence',contexts=[],citations=[{'document_id':'test-a'}],trace_id=str(uuid4()),degraded=True,degraded_reason='EXTERNAL_LLM_SOURCE_NOT_ALLOWED')
    with patch('backend.app.main.current_user',return_value={'id':'test-user'}),patch('backend.app.main.chat.reserve',return_value=(None,None)),patch('backend.app.main.chat.complete',return_value='test-message'),patch('backend.app.main.RAGEngine') as factory:
        factory.return_value.answer.return_value=result
        client=TestClient(create_app(s))
        body=dict(request_id=str(uuid4()),session_id=str(uuid4()),question='synthetic')
        rest=client.post('/api/v1/chat',json=body)
        assert rest.status_code==200 and rest.json()['data']['degraded_reason']==result['degraded_reason']
        stream=client.post('/api/v1/chat/stream',json=body)
        done=stream.text.split('event: done\ndata: ')[1].split('\n\n')[0]
        assert json.loads(done)['degraded_reason']==result['degraded_reason']
        assert 'source_id' not in factory.return_value.answer.call_args.kwargs


@pytest.mark.parametrize('mutation',[None,'document_id','version_id','parent_chunk_id','out_of_range'])
def test_citation_binds_actual_document_version_and_parent(mutation):
    from backend.app.rag_engine import validate_citations
    context=dict(document_id='test-a',version_id='test-v1',parent_id='parent-a')
    citation=dict(document_id='test-a',version_id='test-v1',parent_chunk_id='parent-a')
    if mutation in citation: citation[mutation]='wrong'
    answer='synthetic [2]' if mutation=='out_of_range' else 'synthetic [1]'
    if mutation is None: validate_citations(answer,[context],[citation])
    else:
        with pytest.raises(LLMError): validate_citations(answer,[context],[citation])
