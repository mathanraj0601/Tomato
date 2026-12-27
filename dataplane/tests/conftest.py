import json

import httpx
import pytest_asyncio

from app.main import app


@pytest_asyncio.fixture
async def cache():
    data = {}

    def execute(request):
        assert request.url.path == "/multi-exec"
        results = []
        for command, key, *args in json.loads(request.content):
            if command == "PTTL":
                result = data.get(key, -2)
            elif command == "INCR":
                data[key] = result = data.get(key, 0) + 1
            else:
                assert command == "EXPIRE" and args == [120, "NX"]
                result = int(data[key] == 1)
            results.append({"result": result})
        return httpx.Response(200, json=results)

    async with httpx.AsyncClient(
        base_url="https://redis.test", transport=httpx.MockTransport(execute)
    ) as redis:
        app.state.redis = redis
        yield data
