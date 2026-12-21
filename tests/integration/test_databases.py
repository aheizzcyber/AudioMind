import pytest

from backend.app.main import mysql_status, redis_status

pytestmark = pytest.mark.integration


def test_mysql_select_one(settings, mysql_enabled):
    assert mysql_status(settings) == "ready"
    print("MySQL SELECT 1 = 1")


def test_redis_ping(settings, redis_enabled):
    assert redis_status(settings) == "ready"
    print("Redis PING = PONG")
