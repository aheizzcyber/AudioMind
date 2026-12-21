import asyncio
from contextlib import ExitStack
from socket import socket

import httpx

from backend.app.main import create_app
from backend.app.settings import Settings


def test_live_api_and_real_unreachable_dependencies():
    with ExitStack() as stack:
        ports = []
        for _ in range(4):
            listener = stack.enter_context(socket())
            listener.bind(("127.0.0.1", 0))
            ports.append(listener.getsockname()[1])
        mysql, redis, milvus, ollama = ports
        app = create_app(Settings(
            _env_file=None,
            mysql_host="127.0.0.1",
            mysql_port=mysql,
            mysql_password="phase01-test-only",
            redis_url=f"redis://127.0.0.1:{redis}/0",
            milvus_health_url=f"http://127.0.0.1:{milvus}/healthz",
            ollama_base_url=f"http://127.0.0.1:{ollama}",
        ))

        async def read_health():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://audiomind.test") as client:
                return await client.get("/api/v1/health/live"), await client.get("/api/v1/health")

        live, health = asyncio.run(read_health())

    assert live.status_code == 200
    assert live.json()["data"] == {"liveness": "alive"}
    assert health.status_code == 503
    assert health.json()["data"] == {
        "liveness": "alive",
        "readiness": "not_ready",
        "components": dict.fromkeys(("mysql", "redis", "milvus", "ollama"), "unavailable"),
    }
    assert "phase01-test-only" not in health.text
