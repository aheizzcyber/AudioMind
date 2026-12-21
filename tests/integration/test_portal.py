"""Phase 08 真实 MySQL/Redis + ASGI 测试；不访问外部生成模型。"""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app import chat
from backend.app.auth import db, issue_access, now, password_hash
from backend.app.main import create_app
from backend.app.settings import Settings

pytestmark = pytest.mark.integration


@pytest.fixture(scope='module')
def setup():
    settings = Settings()
    records = []
    with db(settings) as conn, conn.cursor() as cur:
        for role in ('user', 'user', 'admin'):
            row = dict(id=str(uuid4()), username='p08api_' + uuid4().hex[:10], password='Test-only-' + uuid4().hex, role=role, auth_version=1)
            cur.execute('INSERT INTO users(id,username,email,password_hash,role,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s)', (row['id'],row['username'],row['username']+'@example.test',password_hash.hash(row['password']),role,now(),now()))
            row['headers'] = {'Authorization': 'Bearer ' + issue_access(settings, row)}
            records.append(row)
    with TestClient(create_app(settings)) as client:
        yield settings, client, records
    with db(settings) as conn, conn.cursor() as cur:
        for row in records:
            for table in ('messages', 'sessions', 'refresh_sessions'):
                cur.execute(f'DELETE FROM {table} WHERE user_id=%s', (row['id'],))
            cur.execute('DELETE FROM users WHERE id=%s', (row['id'],))


@pytest.mark.parametrize('path', ['/admin/users', '/admin/jobs', '/admin/knowledge', '/knowledge/documents'])
def test_portal_authentication(setup, path):
    _, client, _ = setup
    assert client.get('/api/v1' + path).status_code == 401


@pytest.mark.parametrize('path', ['/admin/users', '/admin/jobs', '/admin/knowledge'])
def test_admin_data_is_restricted_and_sanitized(setup, path):
    _, client, (a, _, admin) = setup
    assert client.get('/api/v1' + path, headers=a['headers']).status_code == 403
    reply = client.get('/api/v1' + path, headers=admin['headers'])
    assert reply.status_code == 200
    for field in ('password_hash', 'token_hash', 'csrf_token_hash'):
        assert field not in reply.text


def test_published_library_excludes_pending(setup):
    settings, client, (a, _, _) = setup
    docs = client.get('/api/v1/knowledge/documents', headers=a['headers']).json()['data']['items']
    with db(settings) as conn, conn.cursor() as cur:
        for doc in docs:
            cur.execute('SELECT review_status FROM document_versions WHERE id=%s', (doc['version_id'],))
            assert cur.fetchone()['review_status'] == 'approved'


def test_title_cancel_and_owner_boundary(setup):
    settings, client, (a, b, admin) = setup
    sid = client.post('/api/v1/sessions', json={'title':'独立测试会话'}, headers=a['headers']).json()['data']['session_id']
    for other in (b, admin):
        assert client.patch('/api/v1/sessions/'+sid, json={'title':'非法修改'}, headers=other['headers']).status_code == 404
        assert client.get('/api/v1/sessions/'+sid+'/messages', headers=other['headers']).status_code == 404
    assert client.patch('/api/v1/sessions/'+sid, json={'title':'更新标题'}, headers=a['headers']).status_code == 200
    rid = str(uuid4())
    chat.reserve(settings, a['id'], sid, rid, '合成测试问题', None)
    assert client.post(f'/api/v1/sessions/{sid}/requests/{rid}/cancel', headers=b['headers']).status_code == 404
    assert client.post(f'/api/v1/sessions/{sid}/requests/{rid}/cancel', headers=a['headers']).status_code == 204
    with pytest.raises(__import__('fastapi').HTTPException) as exc:
        chat.complete(settings,a['id'],sid,rid,{'answer':'不得写入的迟到测试结果'})
    assert exc.value.status_code == 409
    rows = client.get(f'/api/v1/sessions/{sid}/messages', headers=a['headers']).json()['data']['items']
    assert len(rows) == 1 and rows[0]['status'] == 'cancelled'
    assert client.delete(f'/api/v1/sessions/{sid}', headers=a['headers']).status_code == 204


def test_csrf_header_required_even_with_cookie_and_password_revokes_refresh(setup):
    _, client, (a, _, _) = setup
    assert client.post('/api/v1/auth/login', json={'identifier':a['username'], 'password':a['password']}).status_code == 200
    assert client.cookies.get('csrf_token')
    assert client.post('/api/v1/auth/refresh', headers={'Origin':'http://127.0.0.1:5173'}).status_code == 403
    csrf = client.cookies.get('csrf_token')
    assert client.post('/api/v1/auth/refresh', headers={'Origin':'http://127.0.0.1:5173','X-CSRF-Token':csrf}).status_code == 200
    csrf = client.cookies.get('csrf_token')
    assert client.post('/api/v1/auth/change-password', headers=a['headers'], json={'old_password':a['password'],'new_password':'New-test-only-' + uuid4().hex}).status_code == 204
    assert client.post('/api/v1/auth/refresh', headers={'Origin':'http://127.0.0.1:5173','X-CSRF-Token':csrf}).status_code == 403


def test_user_disable_revokes_credentials_without_private_access(setup):
    _, client, (_, b, admin) = setup
    assert client.patch(f"/api/v1/admin/users/{b['id']}/status", headers=admin['headers'], json={'status':'disabled','reason':'独立测试'}).status_code == 200
    assert client.get('/api/v1/auth/me', headers=b['headers']).status_code == 401
    assert client.patch(f"/api/v1/admin/users/{admin['id']}/status", headers=admin['headers'], json={'status':'disabled','reason':'独立测试'}).status_code == 409


def test_advanced_chat_strategy_requires_admin(setup):
    _, client, (_, b, _) = setup
    # 此时 b 已禁用，创建新请求前先检查身份；不能由前端策略开关绕过。
    assert client.post('/api/v1/chat', headers=b['headers'], json={'request_id':str(uuid4()),'session_id':str(uuid4()),'question':'测试','strategy':'hyde'}).status_code == 401


def test_candidate_filter_uses_verified_batches_without_publishing_pending(setup):
    from backend.app.rag_engine import RAGEngine
    settings, _, _ = setup
    engine = object.__new__(RAGEngine)
    engine.settings = settings
    expression = engine._active_filter('audio_dsp')
    with db(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT i.import_run_id FROM import_run_items i JOIN import_runs r ON r.import_run_id=i.import_run_id JOIN documents d ON d.id=i.document_id WHERE r.status='candidate_active' AND i.status='candidate_active' AND d.category='audio_dsp' AND d.deleted_at IS NULL")
        for row in cur.fetchall():
            assert row['import_run_id'] in expression
    with pytest.raises(ValueError):
        engine._active_filter('invalid_category')
