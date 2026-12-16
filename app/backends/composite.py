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