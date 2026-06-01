import asyncio
import json

from fastapi import HTTPException
from starlette.requests import Request

from app.utils.error_handler import handle_http_exception


def _request(path: str = "/") -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": [],
        "query_string": b"",
    }
    return Request(scope)


def test_http_exception_returns_error_envelope():
    async def run():
        resp = await handle_http_exception(
            _request("/api/files/teacher/1"),
            HTTPException(status_code=404, detail="未找到"),
        )
        assert resp.status_code == 404
        body = json.loads(resp.body)
        assert body["error"]["code"] == "HTTP_404"
        assert body["error"]["message"] == "未找到"

    asyncio.run(run())
