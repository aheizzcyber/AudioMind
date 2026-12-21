import pytest
from fastapi.testclient import TestClient
from backend.app.main import create_app
from backend.app.settings import Settings
from backend.app.auth import db

pytestmark=pytest.mark.integration

def settings():
    return Settings()

@pytest.fixture(scope='module')
def client():
    s=settings()
    if not s.mysql_password.get_secret_value(): pytest.skip('AudioMind MySQL not enabled')
    with TestClient(create_app(s)) as c: yield c

def test_register_login_and_admin_boundary(client):
    suffix=__import__('uuid').uuid4().hex[:10]
    body={'username':f'user_{suffix}','email':f'{suffix}@example.test','password':'CorrectHorseBattery12!'}
    r=client.post('/api/v1/auth/register',json=body); assert r.status_code==201
    assert r.json()['data']['role']=='user'
    assert client.post('/api/v1/auth/register',json=body).status_code==409
    r=client.post('/api/v1/auth/login',json={'identifier':body['username'],'password':body['password']}); assert r.status_code==200
    token=r.json()['data']['access_token']; assert '.' in token
    assert client.get('/api/v1/auth/me',headers={'Authorization':f'Bearer {token}'}).status_code==200
    assert client.get('/api/v1/admin/ping',headers={'Authorization':f'Bearer {token}'}).status_code==403
    csrf=client.cookies.get('csrf_token')
    refreshed=client.post('/api/v1/auth/refresh',headers={'Origin':'http://127.0.0.1:5173','X-CSRF-Token':csrf}); assert refreshed.status_code==200
    assert refreshed.json()['data']['access_token'] != token
    assert client.post('/api/v1/auth/change-password',json={'old_password':body['password'],'new_password':'EvenStrongerPassword123!'},headers={'Authorization':f'Bearer {token}'}).status_code==204
    assert client.get('/api/v1/auth/me',headers={'Authorization':f'Bearer {token}'}).status_code==401
    assert client.post('/api/v1/auth/login',json={'identifier':body['username'],'password':'wrong'}).status_code==401
    new_csrf=client.cookies.get('csrf_token')
    # 改密码立即撤销所有刷新会话，旧 Cookie 不能再完成受会话 CSRF 保护的操作。
    assert client.post('/api/v1/auth/logout',headers={'Origin':'http://127.0.0.1:5173','X-CSRF-Token':new_csrf}).status_code==403
    assert client.post('/api/v1/auth/refresh',headers={'Origin':'http://127.0.0.1:5173','X-CSRF-Token':new_csrf}).status_code==403

def test_csrf_rejects_missing_wrong_origin_and_token(client):
    suffix=__import__('uuid').uuid4().hex[:10]
    body={'username':f'csrf_{suffix}','email':f'{suffix}@example.test','password':'CorrectHorseBattery12!'}
    assert client.post('/api/v1/auth/register',json=body).status_code==201
    assert client.post('/api/v1/auth/login',json={'identifier':body['username'],'password':body['password']}).status_code==200
    assert client.post('/api/v1/auth/refresh').status_code==403
    csrf=client.cookies.get('csrf_token')
    assert client.post('/api/v1/auth/refresh',headers={'Origin':'https://evil.example','X-CSRF-Token':csrf}).status_code==403
    assert client.post('/api/v1/auth/refresh',headers={'Origin':'http://127.0.0.1:5173','X-CSRF-Token':'wrong'}).status_code==403

def test_invalid_inputs_jwt_and_rate_limit(client):
    assert client.post('/api/v1/auth/register',json={'username':'x','email':'bad','password':'short'}).status_code==422
    assert client.post('/api/v1/auth/register',json={'username':'badmail','email':'root@.com','password':'CorrectHorseBattery12!'}).status_code==422
    suffix=__import__('uuid').uuid4().hex[:10]; body={'username':f'limit_{suffix}','email':f'{suffix}@example.test','password':'CorrectHorseBattery12!'}
    assert client.post('/api/v1/auth/register',json=body).status_code==201
    for _ in range(5): assert client.post('/api/v1/auth/login',json={'identifier':body['username'],'password':'wrong'}).status_code==401
    assert client.post('/api/v1/auth/login',json={'identifier':body['username'],'password':'wrong'}).status_code==429
    good=client.post('/api/v1/auth/login',json={'identifier':body['username'],'password':body['password']})
    assert good.status_code==429
    assert client.get('/api/v1/auth/me',headers={'Authorization':'Bearer a.b.c'}).status_code==401
    assert client.get('/api/v1/auth/me').status_code==401

def test_disabled_account_loses_existing_access(client):
    suffix=__import__('uuid').uuid4().hex[:10]; body={'username':f'disabled_{suffix}','email':f'{suffix}@example.test','password':'CorrectHorseBattery12!'}
    assert client.post('/api/v1/auth/register',json=body).status_code==201
    login=client.post('/api/v1/auth/login',json={'identifier':body['username'],'password':body['password']}); assert login.status_code==200
    token=login.json()['data']['access_token']; user_id=login.json()['data']['user']['id']
    conn=db(Settings())
    try:
        with conn.cursor() as cur: cur.execute("UPDATE users SET status='disabled' WHERE id=%s",(user_id,))
    finally: conn.close()
    assert client.get('/api/v1/auth/me',headers={'Authorization':f'Bearer {token}'}).status_code==401
