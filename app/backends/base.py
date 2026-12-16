from abc import ABC, abstractmethod


class Backend(ABC):

    @abstractmethod
    async def write(
        self,
        path: str,
        content: str,
    ) -> bool:
        """将内容写入指定路径。"""
        ...