"""仅使用合成数据和 mock HTTP；不写入真实授权策略。"""
import json
from unittest.mock import patch
import pytest

from backend.app.authorized_context import build_view, prose_ranges, sha256, messages_for
from backend.app.llm_policy import LLMError, verify_payload
from backend.app.rag_engine import LLMAdapter, RAGEngine, Reranker
from test_llm_policy import policy


@pytest.mark.parametrize('mutation',['missing_hash','wrong_hash','context_hash','missing_spans','missing_span_hash','wrong_span_hash','negative','overflow','bool_offset','region','workspace','legacy'])
def test_strict_gate_blocks_before_http(policy,mutation):
    settings,a,_,_=policy
    payload=json.loads(settings.llm_policy_path.read_text()); grant=payload['grants'][0]
    if mutation=='missing_hash': grant.pop('content_hash')
    if mutation=='wrong_hash': grant['content_hash']='0'*64
    if mutation=='context_hash': a['content_hash']='0'*64
    if mutation=='missing_spans': grant.pop('allowed_spans')
    if mutation=='missing_span_hash': grant['allowed_spans'][0].pop('sha256')
    if mutation=='wrong_span_hash': grant['allowed_spans'][0]['sha256']='0'*64
    if mutation=='negative': grant['allowed_spans'][0]['char_start']=-1
    if mutation=='overflow': grant['allowed_spans'][0]['char_end']=10000
    if mutation=='bool_offset': grant['allowed_spans'][0]['char_start']=False
    if mutation=='region': grant['region_evidence']['verified']=False
    if mutation=='workspace': grant['region_evidence']['workspace_id']=''
    if mutation=='legacy': payload['schema_version']=1
    settings.llm_policy_path.write_text(json.dumps(payload))
    with patch('backend.app.rag_engine.httpx.post') as http:
        with pytest.raises(LLMError): LLMAdapter(settings).complete([{'role':'user','content':'test'}],contexts=[a])
        http.assert_not_called()


def test_media_and_embed_excluded_without_changing_document():
    text='# 原理\n\n仅覆盖的课程正文。\n\n[图片已移除]\n\n<audio src="third-party"/>\n\n[第三方引用](https://example.invalid)\n\n后续纯文本课程正文。'
    spans=prose_ranges(text)
    assert [text[s['char_start']:s['char_end']] for s in spans]==['仅覆盖的课程正文。','后续纯文本课程正文。']
    document=dict(source_id='synthetic_test',document_id='a',version_id='1',license='TEST-ONLY',content_hash=sha256(text),content=text,parent_start=0,parent_end=len(text),parent_content=text)
    context=dict(document, parent_id='parent-a',attribution='测试署名')
    views=build_view(document,context,dict(content_hash=sha256(text),allowed_spans=spans))
    assert len(views)==2 and document['content']==text
    assert 'content' in views[0] and 'parent_content' not in views[0]
    assert all(v['span_sha256']==sha256(text[v['char_start']:v['char_end']]) for v in views)


@pytest.mark.parametrize('embed',['<iframe>\n\nThird party plain text.\n\n</iframe>','<CustomComponent>\n\nUnknown plain content.','<!--\n\nHidden third party.\n\n-->'])
def test_multiline_embedded_prose_not_selected(embed):
    text='Safe course prose.\n\n'+embed
    assert [text[r['char_start']:r['char_end']] for r in prose_ranges(text)]==['Safe course prose.']


def test_final_serialized_payload_cannot_smuggle_text(policy):
    s,a,_,_=policy
    from backend.app.llm_policy import authorize
    views=authorize(s,[a],'rag_answer')
    payload=dict(model=s.llm_model,messages=messages_for('test',views,'rag_answer'),temperature=.1,max_tokens=50)
    good=json.dumps(payload).encode()
    assert verify_payload(s,good,[a],'test','rag_answer')==views
    payload['messages'][1]['content']+=' UNAUTHORIZED_SECRET'
    with pytest.raises(LLMError): verify_payload(s,json.dumps(payload).encode(),[a],'test','rag_answer')


def test_adapter_rejects_extra_raw_messages(policy):
    s,a,_,_=policy
    with patch('backend.app.rag_engine.httpx.post') as http:
        with pytest.raises(LLMError): LLMAdapter(s).complete([{'role':'user','content':'test'},{'role':'system','content':'UNAUTHORIZED'}],contexts=[a])
        http.assert_not_called()


def test_revoked_between_build_and_send_has_no_http(policy):
    s,a,_,save=policy
    from backend.app.llm_policy import authorize as real_authorize
    def initial(*args):
        view=real_authorize(*args); save([]); return view
    with patch('backend.app.rag_engine.authorize',side_effect=initial),patch('backend.app.rag_engine.httpx.post') as http:
        with pytest.raises(LLMError): LLMAdapter(s).complete([{'role':'user','content':'test'}],contexts=[a])
        http.assert_not_called()


def test_local_extractive_is_usable_and_never_generated(policy):
    s,a,_,save=policy; save([])
    engine=RAGEngine(s,reranker=Reranker())
    evidence=dict(a,section_path='本地',content='原文片段')
    citation=dict(document_id=a['document_id'],version_id=a['version_id'],parent_chunk_id=a['parent_id'],excerpt='原文片段')
    with patch.object(engine,'run',return_value={'contexts':[evidence],'citations':[citation]}),patch('backend.app.rag_engine.httpx.post') as http:
        result=engine.answer('test')
    assert result['answer_type']=='extractive'
    assert '非生成式答案' in result['answer'] and '原文片段' in result['answer']
    assert result['citations']==[citation] and result['usage'] is None
    http.assert_not_called()


def test_transmitted_bytes_contain_only_projected_text(policy):
    from test_llm_policy import response
    s,a,_,_=policy
    a['section_path']='UNAUTHORIZED_METADATA'; a['attribution']='UNAUTHORIZED_METADATA'
    with patch('backend.app.rag_engine.httpx.post',return_value=response()) as http:
        LLMAdapter(s).complete([{'role':'user','content':'test question'}],contexts=[a])
    sent=http.call_args.kwargs['content']
    assert isinstance(sent,bytes)
    assert b'Synthetic authorized prose.' in sent
    assert b'UNAUTHORIZED_METADATA' not in sent
    assert 'json' not in http.call_args.kwargs


def test_actual_request_tamper_is_blocked_before_http(policy):
    s,a,_,_=policy
    from backend.app.llm_policy import verify_payload as real_verify
    def tamper(settings,body,contexts,question,purpose):
        altered=json.loads(body); altered['messages'][1]['content']+=' UNAUTHORIZED'
        return real_verify(settings,json.dumps(altered).encode(),contexts,question,purpose)
    with patch('backend.app.rag_engine.verify_payload',side_effect=tamper),patch('backend.app.rag_engine.httpx.post') as http:
        with pytest.raises(LLMError): LLMAdapter(s).complete([{'role':'user','content':'test'}],contexts=[a])
        http.assert_not_called()


def test_changed_authoritative_document_blocks(policy,monkeypatch):
    s,a,_,_=policy
    original=__import__('backend.app.llm_policy',fromlist=['load_document']).load_document
    def changed(settings,c):
        doc=original(settings,c); doc['content']+=' changed'; return doc
    monkeypatch.setattr('backend.app.llm_policy.load_document',changed)
    with patch('backend.app.rag_engine.httpx.post') as http:
        with pytest.raises(LLMError): LLMAdapter(s).complete([],contexts=[a])
        http.assert_not_called()
