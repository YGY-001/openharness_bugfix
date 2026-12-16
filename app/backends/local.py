import asyncio
from pathlib import Path

from app.backends.base import Backend


class LocalFSBackend(Backend):

    def __init__(self, root: Path):
        self.root = root.resolve()

    def _resolve(self, path: str) -> Path:
        """将虚拟路径转换为工作目录中的真实路径。"""

        relative = Path(path.lstrip("/"))

        if relative.anchor or ".." in relative.parts or ":" in path:
            raise ValueError("Invalid workspace path")

        target = (self.root / relative).resolve()

        if target == self.root or not target.is_relative_to(self.root):
            raise ValueError("Invalid workspace path")

        return target

    async def write(
        self,
        path: str,
        content: str,
    ) -> bool:

        target = self._resolve(path)

        await asyncio.to_thread(
            target.parent.mkdir,
            parents=True,
            exist_ok=True,
        )

        await asyncio.to_thread(
            target.write_text,
            content,
            encoding="utf-8",
        )

        return True