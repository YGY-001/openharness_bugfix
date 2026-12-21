import asyncio
import logging

from pathlib import Path, PurePosixPath

from app.backends.base import Backend
from app.backends.local import LocalFSBackend

from app.sandbox.sandbox import (
    SecuritySandbox,
    SandboxUnavailableError,
    get_docker_availability,
)


logger = logging.getLogger("sandbox_backend")

class SandboxBackend(Backend):
    """将 Docker 沙箱适配为统一的 Backend 接口。"""

    def __init__(
        self,
        sandbox: SecuritySandbox | None = None,
        fallback: Backend | None = None,
        root: Path | None = None,
    ):
        self._sandbox = sandbox

        self._fallback = fallback

        if root is not None:
            self.root = Path(root).resolve()
        elif sandbox is not None:
            self.root = Path(sandbox.project_root).resolve()
        else:
            self.root = Path.cwd().resolve()

        if (
            sandbox is not None
            and Path(sandbox.project_root).resolve() != self.root
        ):
            raise ValueError(
                "Sandbox project_root does not match backend root"
            )

        self._active = (
            sandbox is not None
            and sandbox.is_running
        )

        self._started_here = False
        self._using_fallback = False


    @property
    def is_sandboxed(self) -> bool:
        """当前是否启用了运行中的 Docker 沙箱。"""

        return (
            self._active
            and self._sandbox is not None
            and self._sandbox.is_running
        )

    async def start(self) -> None:
        """优先启动 Docker 沙箱，不可用时降级到备用文件系统。"""

        if self.is_sandboxed:
            return

        availability = await asyncio.to_thread(
            get_docker_availability
        )

        if availability.available:
            try:
                if self._sandbox is None:
                    self._sandbox = SecuritySandbox(
                        project_root=self.root,
                        auto_build=True,
                    )

                await self._sandbox.start()

                self._active = True
                self._started_here = True
                self._using_fallback = False

                logger.info(
                    "[SandboxBackend] Docker sandbox started"
                )

                return

            except (SandboxUnavailableError, OSError) as exc:
                logger.warning(
                    f"[SandboxBackend] Docker startup failed: {exc}"
                )

        else:
            logger.warning(
                f"[SandboxBackend] Docker unavailable: "
                f"{availability.reason}"
            )

        # 文件系统降级
        self._active = False
        self._started_here = False

        if self._fallback is None:
            self._fallback = LocalFSBackend(
                root=self.root
            )

            logger.info(
                "[SandboxBackend] Fallback to LocalFSBackend"
            )

        else:
            logger.info(
                "[SandboxBackend] Using existing fallback backend"
            )

        self._using_fallback = True

    async def stop(self) -> None:
        """停止当前 Backend 启动的沙箱并退出降级模式。"""

        if self._started_here and self._sandbox is not None:
            await self._sandbox.stop()

            self._active = False
            self._started_here = False

            logger.info(
                "[SandboxBackend] Docker sandbox stopped"
            )

        self._using_fallback = False
    def _resolve(self, path: str) -> PurePosixPath:
        """将虚拟路径转换为容器内工作目录路径。"""

        if (
            not path
            or "\x00" in path
            or "\\" in path
            or ":" in path
        ):
            raise ValueError("Invalid sandbox path")

        relative = PurePosixPath(
            path.lstrip("/")
        )

        if ".." in relative.parts:
            raise ValueError("Invalid sandbox path")

        return PurePosixPath("/workspace") / relative

    def _require_sandbox(self) -> SecuritySandbox:
        """获取已启动的 Docker 沙箱。"""

        if self._using_fallback:
            raise SandboxUnavailableError(
                "Docker sandbox is unavailable. "
                "File operations are available through the fallback "
                "backend, but command execution is disabled."
            )

        if not self.is_sandboxed or self._sandbox is None:
            raise SandboxUnavailableError(
                "SandboxBackend is not active"
            )

        return self._sandbox
    def _require_fallback(self) -> Backend:
        """获取当前启用的备用文件系统后端。"""

        if not self._using_fallback or self._fallback is None:
            raise SandboxUnavailableError(
                "Fallback backend is not active"
            )

        return self._fallback

    async def exec(
        self,
        command: list[str],
        *,
        cwd: str | Path | None = None,
        stdin: str | None = None,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[int, str, str]:
        """通过沙箱执行命令。"""

        sandbox = self._require_sandbox()

        return await sandbox.exec(
            command,
            cwd=cwd,
            stdin=stdin,
            env=env,
            timeout=timeout,
        )
    async def exec_python(
        self,
        code: str,
        *,
        timeout: float = 30.0,
    ) -> tuple[int, str, str]:
        """通过沙箱执行 Python 代码。"""

        sandbox = self._require_sandbox()

        return await sandbox.exec_python(
            code,
            timeout=timeout,
        )

    async def exec_shell(
        self,
        command: str,
        *,
        timeout: float = 30.0,
    ) -> tuple[int, str, str]:
        """通过沙箱执行 Shell 命令。"""

        sandbox = self._require_sandbox()

        return await sandbox.exec_shell(
            command,
            timeout=timeout,
        )

    async def write(
            self,
            path: str,
            content: str,
    ) -> bool:
        """向沙箱或备用文件系统写入文件。"""

        resolved = self._resolve(path)

        if self.is_sandboxed:

            sandbox = self._require_sandbox()

            parent = str(resolved.parent)

            success = await sandbox.mkdir(parent)

            if not success:
                return False

            return await sandbox.write_file(
                str(resolved),
                content,
            )

        fallback = self._require_fallback()

        return await fallback.write(
            path,
            content,
        )

    async def read(self, path: str) -> str:
        """从沙箱或备用文件系统读取文件。"""

        resolved = self._resolve(path)

        if self.is_sandboxed:
            sandbox = self._require_sandbox()

            return await sandbox.read_file(
                str(resolved)
            )

        fallback = self._require_fallback()

        return await fallback.read(path)

    async def list_dir(
            self,
            path: str,
    ) -> list[str]:
        """列出沙箱或备用文件系统的目录内容。"""

        resolved = self._resolve(path)

        if self.is_sandboxed:
            sandbox = self._require_sandbox()

            return await sandbox.list_dir(
                str(resolved)
            )

        fallback = self._require_fallback()

        return await fallback.list_dir(path)

    async def exists(self, path: str) -> bool:
        """检查文件或目录是否存在。"""

        resolved = self._resolve(path)

        if self.is_sandboxed:
            sandbox = self._require_sandbox()

            return (
                    await sandbox.file_exists(str(resolved))
                    or await sandbox.dir_exists(str(resolved))
            )

        fallback = self._require_fallback()

        return await fallback.exists(path)

    async def mkdir(self, path: str) -> bool:
        """在当前文件系统中创建目录。"""

        resolved = self._resolve(path)

        if self.is_sandboxed:
            sandbox = self._require_sandbox()

            return await sandbox.mkdir(
                str(resolved)
            )

        fallback = self._require_fallback()

        return await fallback.mkdir(path)

    async def delete(self, path: str) -> bool:
        """删除当前工作区内的文件或目录。"""

        resolved = self._resolve(path)

        if resolved == PurePosixPath("/workspace"):
            raise ValueError(
                "Cannot delete sandbox workspace root"
            )

        if self.is_sandboxed:
            sandbox = self._require_sandbox()

            return await sandbox.delete(
                str(resolved)
            )

        fallback = self._require_fallback()

        return await fallback.delete(path)




