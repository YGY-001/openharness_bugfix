import asyncio
import re
from pathlib import Path

import httpx


PROJECT_ROOT = Path(__file__).resolve().parents[1]

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"

DEV_URL = "http://localhost:5173"

BUILD_URL = "http://127.0.0.1:8000"


async def check_development(client: httpx.AsyncClient):
    # 1. 检查 Vite 开发服务器首页
    response = await client.get(f"{DEV_URL}/")

    assert response.status_code == 200

    assert "text/html" in response.headers["content-type"]

    assert 'id="root"' in response.text

    # 2. 检查开发模式入口
    assert "/src/main.jsx" in response.text

    assert "/@vite/client" in response.text

    # 3. 检查开发模式的任务详情路由
    detail = await client.get(
        f"{DEV_URL}/task/task_demo",
        headers={"Accept": "text/html"},
    )

    assert detail.status_code == 200

    assert 'id="root"' in detail.text

    # 4. 验证 Vite 的 API 代理
    health = await client.get(
        f"{DEV_URL}/api/health"
    )

    assert health.status_code == 200

    assert "application/json" in health.headers["content-type"]

    data = health.json()

    assert data["status"] in {"healthy", "degraded"}

    print("PASS: Vite development mode")

    return data


async def check_production(client: httpx.AsyncClient):
    # 1. 检查 FastAPI 托管的首页
    response = await client.get(f"{BUILD_URL}/")

    assert response.status_code == 200

    assert "text/html" in response.headers["content-type"]

    assert 'id="root"' in response.text

    # 2. 构建版本不应该包含开发入口
    assert "/src/main.jsx" not in response.text

    assert "/@vite/client" not in response.text

    # 3. 检查服务返回的首页是否与本地构建产物一致
    index = FRONTEND_DIST / "index.html"

    assert index.is_file()

    assert response.content == index.read_bytes()

    # 4. 提取 JS 和 CSS 文件
    urls = re.findall(
        r'(?:src|href)="(/assets/[^"]+)"',
        response.text,
    )

    assert any(url.endswith(".js") for url in urls)
    assert any(url.endswith(".css") for url in urls)

    # 5. 检查静态资源是否与本地构建文件一致
    for url in urls:
        resource = await client.get(
            f"{BUILD_URL}{url}"
        )

        assert resource.status_code == 200

        local_file = FRONTEND_DIST / url.lstrip("/")

        assert local_file.is_file()

        assert resource.content == local_file.read_bytes()

        print("PASS: asset", url)

    # 6. 检查任务详情刷新
    detail = await client.get(
        f"{BUILD_URL}/task/task_demo"
    )

    assert detail.status_code == 200

    assert detail.content == response.content

    # 7. 检查后端接口
    health = await client.get(
        f"{BUILD_URL}/api/health"
    )

    assert health.status_code == 200

    data = health.json()

    assert data["status"] in {"healthy", "degraded"}

    print("PASS: FastAPI production build")

    return data


async def test_frontend_modes():
    async with httpx.AsyncClient(
        timeout=15,
        trust_env=False,
    ) as client:

        dev_health = await check_development(client)

        build_health = await check_production(client)

        # 两个入口应连接同一版本的后端
        assert dev_health["version"] == build_health["version"]

        assert (
            dev_health["components"]["agent_registry"]
            == build_health["components"]["agent_registry"]
        )

        print("PASS: frontend modes and API compatibility")


if __name__ == "__main__":
    asyncio.run(test_frontend_modes())