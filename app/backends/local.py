import asyncio
from pathlib import Path

from app.backends.base import Backend
import shutil

class LocalFSBackend(Backend):

    def __init__(self, root: Path):
        self.root = root.resolve()

    def _resolve(
            self,
            path: str,
            *,
            allow_root: bool = False,
    ) -> Path:
        """将虚拟路径转换为工作目录中的真实路径。"""

        relative = Path(path.lstrip("/"))

        if (
                relative.anchor
                or ".." in relative.parts
                or ":" in path
                or "\x00" in path
        ):
            raise ValueError("Invalid workspace path")

        target = (self.root / relative).resolve()

        if not target.is_relative_to(self.root):
            raise ValueError("Invalid workspace path")

        if target == self.root and not allow_root:
            raise ValueError("Workspace root is not allowed")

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

    async def read(self, path: str) -> str:
        """读取本地文件。"""

        target = self._resolve(path)

        return await asyncio.to_thread(
            target.read_text,
            encoding="utf-8",
        )

    async def list_dir(
        self,
        path: str,
    ) -> list[str]:
        """列出本地目录内容。"""

        target = self._resolve(
            path,
            allow_root=True,
        )

        def _list() -> list[str]:

            if not target.is_dir():
                return []

            return sorted(
                child.name + ("/" if child.is_dir() else "")
                for child in target.iterdir()
            )

        return await asyncio.to_thread(_list)

    async def exists(self, path: str) -> bool:
        """判断本地文件或目录是否存在。"""

        target = self._resolve(
            path,
            allow_root=True,
        )

        return await asyncio.to_thread(
            target.exists
        )

    async def mkdir(self, path: str) -> bool:
        """创建本地目录。"""

        target = self._resolve(
            path,
            allow_root=True,
        )

        await asyncio.to_thread(
            target.mkdir,
            parents=True,
            exist_ok=True,
        )

        return True

    async def delete(self, path: str) -> bool:
        """删除本地工作区内的文件或目录。"""

        target = self._resolve(path)

        def _delete() -> bool:

            if not target.exists():
                return False

            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()

            return True

        return await asyncio.to_thread(_delete)


