import asyncio

from app.core.llm_integration.client import _get_shared_httpx_client, close_shared_httpx_client


def test_shared_httpx_same_loop_same_instance():
    async def inner():
        a = await _get_shared_httpx_client()
        b = await _get_shared_httpx_client()
        assert a is b

    asyncio.run(inner())


def test_sequential_asyncio_run_each_gets_own_httpx_client():
    async def grab():
        return await _get_shared_httpx_client()

    c1 = asyncio.run(grab())
    c2 = asyncio.run(grab())
    assert c1 is not c2

    async def shutdown():
        await close_shared_httpx_client()

    asyncio.run(shutdown())
