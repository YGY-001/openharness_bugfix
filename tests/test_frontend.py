import asyncio
import re
from unittest.mock import patch

import httpx

from app import main


async def test_frontend():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app),
        base_url="http://test",
    ) as api:

        # 1. 验证首页
        res = await api.get("/")

        assert res.status_code == 200

        assert "text/html" in res.headers["content-type"], (
            "Run npm run build first"
        )

        assert 'id="root"' in res.text

        # 2. 从 HTML 中提取静态资源地址
        urls = re.findall(
            r'(?:src|href)="(/assets/[^"]+)"',
            res.text,
        )

        assert any(url.endswith(".js") for url in urls)
        assert any(url.endswith(".css") for url in urls)

        # 3. 验证真实 JS 和 CSS 文件
        for url in urls:
            asset = await api.get(url)

            assert asset.status_code == 200, url
            assert asset.content

            assert "text/html" not in asset.headers["content-type"]

            print("PASS", url)

        # 4. 验证不存在的静态文件
        assert (
            await api.get("/assets/missing.js")
        ).status_code == 404

        # 5. 验证不存在的 API
        assert (
            await api.get("/api/missing")
        ).status_code == 404

        # 6. 模拟没有构建前端的情况
        with patch.object(
            main,
            "FRONTEND_DIST",
            main.FRONTEND_DIST / "missing",
        ):
            info = await api.get("/")

            assert info.json()["docs"] == "/docs"

        print("PASS: homepage, assets, 404, fallback")
        # 7. 验证直接访问任务详情页面
        page = await api.get(
            "/task/task_demo?from=history"
        )

        assert page.status_code == 200

        assert "text/html" in page.headers["content-type"]

        assert page.content == res.content

        assert not page.history

        # 8. 验证网站图标
        icon = await api.get("/vite.svg")

        assert icon.status_code == 200

        assert "image/svg+xml" in icon.headers["content-type"]

        # 9. 验证错误路径不会返回 HTML 首页
        for path in (
            "/api",
            "/api/missing",
            "/assets/missing.js",
            "/missing.css",
        ):
            missing = await api.get(path)

            assert missing.status_code == 404, path

        # 10. 验证 API 原有的请求方法限制
        assert (
            await api.get("/api/bug/submit")
        ).status_code == 405

        # 11. 验证 OpenAPI 文档
        schema = await api.get("/openapi.json")

        assert "/api/health" in schema.json()["paths"]

        assert "/task/{task_id}" not in schema.json()["paths"]

        # 12. 验证没有前端构建文件时的情况
        with patch.object(
            main,
            "FRONTEND_DIST",
            main.FRONTEND_DIST / "missing",
        ):
            assert (
                await api.get("/task/task_demo")
            ).status_code == 404

        print("PASS: SPA refresh and route boundaries")

if __name__ == "__main__":
    asyncio.run(test_frontend())