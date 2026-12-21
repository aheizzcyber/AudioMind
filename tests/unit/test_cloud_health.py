from unittest.mock import Mock

from backend.app.main import milvus_status
from backend.app.settings import Settings


def test_cloud_health_uses_authenticated_sdk_not_local_http(monkeypatch):
    client = Mock()
    factory = Mock(return_value=client)
    monkeypatch.setattr('pymilvus.MilvusClient', factory)
    monkeypatch.setattr('backend.app.main.httpx.get', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('cloud must not use local HTTP probe')))
    settings = Settings(_env_file=None, milvus_deployment='cloud', milvus_uri='https://cluster.example.test', milvus_token='test-only')
    assert milvus_status(settings) == 'ready'
    assert factory.call_args.kwargs['uri'] == settings.milvus_uri
    client.list_collections.assert_called_once()
    client.close.assert_called_once()


def test_cloud_health_missing_token_and_failure(monkeypatch):
    settings = Settings(_env_file=None, milvus_deployment='cloud', milvus_token='')
    assert milvus_status(settings) == 'unconfigured'
    monkeypatch.setattr('pymilvus.MilvusClient', Mock(side_effect=RuntimeError('provider failure')))
    settings.milvus_token = __import__('pydantic').SecretStr('test-only')
    assert milvus_status(settings) == 'unavailable'
