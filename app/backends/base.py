from abc import ABC, abstractmethod


class Backend(ABC):
    """统一文件系统后端接口。"""

    @abstractmethod
    async def read(self, path: str) -> str:
        """读取文件内容。"""
        ...

    @abstractmethod
    async def write(
        self,
        path: str,
        content: str,
    ) -> bool:
        """写入文件内容。"""
        ...

    @abstractmethod
    async def list_dir(self, path: str) -> list[str]:
        """列出目录内容。"""
        ...

    @abstractmethod
    async def delete(self, path: str) -> bool:
        """删除文件或目录。"""
        ...

    @abstractmethod
    async def exists(self, path: str) -> bool:
        """判断文件或目录是否存在。"""
        ...

    @abstractmethod
    async def mkdir(self, path: str) -> bool:
        """创建目录。"""
        ...