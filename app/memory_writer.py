import asyncio
import logging

from dataclasses import dataclass

from app.redis_memory import LongTermMemory
from app.vector_memory import save_vector


logger = logging.getLogger(__name__)


@dataclass
class MemoryWrite:
    """一次长期记忆写入请求。"""

    memory: LongTermMemory

    field: str

    value: str

    scope: str

    vector: list[float]

class MemoryWriter:
    """负责在后台写入长期记忆。"""

    def __init__(self):

        self._queue: asyncio.Queue[
            MemoryWrite | None
        ] | None = None

        self._worker: asyncio.Task[None] | None = None

    def start(self) -> None:
        """启动后台写入协程。"""

        # 避免重复启动。
        if (
            self._worker is not None
            and not self._worker.done()
        ):
            return

        # 创建最大容量为 100 的异步队列。
        self._queue = asyncio.Queue(
            maxsize=100
        )

        # 创建独立的后台协程任务。
        self._worker = asyncio.create_task(
            self._run(self._queue),
            name="memory-writer",
        )

    async def submit(
        self,
        job: MemoryWrite,
    ) -> None:
        """提交一次记忆写入请求。"""

        # 后台消费者没有启动时，直接执行写入。
        if (
            self._queue is None
            or self._worker is None
            or self._worker.done()
        ):
            await self._write(job)
            return

        # 正常情况下，将任务交给后台队列。
        await self._queue.put(job)

    async def _write(
        self,
        job: MemoryWrite,
    ) -> None:
        """实际执行 Redis 和向量数据库写入。"""

        try:
            # 第一步：保存长期事实。
            saved = await job.memory.store_fact(
                job.field,
                job.value,
            )

            # 第二步：保存向量索引。
            if saved and job.vector:

                await asyncio.to_thread(
                    save_vector,
                    job.scope,
                    job.field,
                    job.vector,
                )

        except Exception:
            logger.exception(
                "Memory write failed"
            )
    async def _run(
        self,
        queue: asyncio.Queue[MemoryWrite | None],
    ) -> None:
        """持续消费队列中的记忆写入任务。"""

        while True:

            # 等待新的写入任务。
            job = await queue.get()

            try:
                # 收到停止信号。
                if job is None:
                    return

                # 执行数据库写入。
                await self._write(job)

            finally:
                # 标记当前任务已经处理结束。
                queue.task_done()

    async def stop(self) -> None:
        """处理完已有的写入任务后停止消费者。"""

        queue = self._queue
        worker = self._worker

        if queue is None or worker is None:
            return

        # 后续提交不再进入这个队列。
        self._queue = None

        # 将停止信号放到队列末尾。
        if not worker.done():
            await queue.put(None)

        # 等待消费者处理完已有任务并退出。
        await worker

        self._worker = None

memory_writer = MemoryWriter()