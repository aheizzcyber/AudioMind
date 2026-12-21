import os

import pytest

from backend.app.settings import Settings


@pytest.fixture
def settings():
    return Settings()


@pytest.fixture
def mysql_enabled():
    if os.environ.get("AUDIOMIND_TEST_MYSQL") != "1":
        pytest.skip("未启用独立 MySQL 实例测试")


@pytest.fixture
def redis_enabled():
    if os.environ.get("AUDIOMIND_TEST_REDIS") != "1":
        pytest.skip("未启用独立 Redis 实例测试")


@pytest.fixture
def ollama_enabled():
    if os.environ.get("AUDIOMIND_TEST_OLLAMA") != "1":
        pytest.skip("未启用本机 Ollama 测试")


@pytest.fixture
def milvus_enabled():
    if os.environ.get("AUDIOMIND_TEST_MILVUS") != "1":
        pytest.skip("未启用独立 Milvus 实例测试")
