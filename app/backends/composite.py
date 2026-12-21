from app.backends.base import Backend


class CompositeBackend(Backend):

    def __init__(
        self,
        default: Backend,
        routes: dict[str, Backend] | None = None,
    ):
        self.default = default
        self.routes = routes or {}

        self._sorted_prefixes = sorted(
            self.routes,
            key=len,
            reverse=True,
        )

    def _resolve(
        self,
        path: str,
    ) -> tuple[Backend, str]:

        normalized = "/" + path.lstrip("/")

        for prefix in self._sorted_prefixes:

            base = "/" + prefix.strip("/")

            if (
                normalized == base
                or normalized.startswith(base + "/")
            ):
                return self.routes[prefix], normalized

        return self.default, normalized

    async def write(
        self,
        path: str,
        content: str,
    ) -> bool:

        backend, resolved_path = self._resolve(path)

        return await backend.write(
            resolved_path,
            content,
        )

    async def read(self, path: str) -> str:
        """根据虚拟路径选择后端并读取文件。"""

        backend, resolved_path = self._resolve(path)

        return await backend.read(resolved_path)

    async def list_dir(
        self,
        path: str,
    ) -> list[str]:
        """根据虚拟路径选择后端并列出目录。"""

        backend, resolved_path = self._resolve(path)

        return await backend.list_dir(resolved_path)
    async def delete(self, path: str) -> bool:
        """根据虚拟路径选择后端并删除文件。"""

        backend, resolved_path = self._resolve(path)

        return await backend.delete(resolved_path)
    async def exists(self, path: str) -> bool:
        """根据虚拟路径选择后端并检查存在性。"""

        backend, resolved_path = self._resolve(path)

        return await backend.exists(resolved_path)

    async def mkdir(self, path: str) -> bool:
        """根据虚拟路径选择后端并创建目录。"""

        backend, resolved_path = self._resolve(path)

        return await backend.mkdir(resolved_path)
    def which_backend(self, path: str) -> str:
        """返回指定路径实际使用的 Backend 类型名称。"""

        backend, _ = self._resolve(path)

        return type(backend).__name__
    def add_route(
        self,
        prefix: str,
        backend: Backend,
    ) -> None:
        """添加或更新一个路径路由。"""

        self.routes[prefix] = backend

        self._sorted_prefixes = sorted(
            self.routes,
            key=len,
            reverse=True,
        )


