import hashlib
import logging
import math
import os

from functools import lru_cache
from pathlib import Path

import httpx
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent.parent

load_dotenv(
    ROOT / ".env",
    override=False,
)

logger = logging.getLogger(__name__)


async def embed_problem(
    language: str,
    description: str,
) -> list[float]:
    """将问题描述转换为语义向量。"""

    url = os.getenv("EMBEDDING_API_URL", "").rstrip("/")
    key = os.getenv("EMBEDDING_API_KEY")
    model = os.getenv("EMBEDDING_MODEL")

    if not (
        url
        and key
        and model
        and description.strip()
    ):
        return []

    try:
        async with httpx.AsyncClient(timeout=8) as client:

            response = await client.post(
                f"{url}/embeddings",
                headers={
                    "Authorization": f"Bearer {key}"
                },
                json={
                    "model": model,
                    "input": (
                        f"{language}\n"
                        f"{description.strip()[:1000]}"
                    ),
                },
            )

            response.raise_for_status()

            raw = response.json()["data"][0]["embedding"]

            if not isinstance(raw, list):
                return []

            vector = [
                float(x)
                for x in raw
            ]

            if (
                any(vector)
                and all(math.isfinite(x) for x in vector)
            ):
                return vector

    except (
        httpx.HTTPError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OverflowError,
    ) as exc:
        logger.warning(
            "Embedding failed: %s",
            type(exc).__name__,
        )

    return []

@lru_cache(maxsize=1)
def _collection():
    """获取当前 Embedding 模型对应的向量集合。"""

    import chromadb

    client = chromadb.PersistentClient(
        path=str(ROOT / "data" / "chroma_db")
    )

    model = os.environ["EMBEDDING_MODEL"]

    tag = hashlib.sha256(
        model.encode()
    ).hexdigest()[:16]

    return client.get_or_create_collection(
        name=f"fixes_v1_{tag}",
        embedding_function=None,
        metadata={
            "hnsw:space": "cosine",
        },
    )

def save_vector(
    scope: str,
    field: str,
    vector: list[float],
) -> None:
    """保存历史问题的向量索引。"""

    try:
        _collection().upsert(
            ids=[
                f"{scope}:{field}"
            ],
            embeddings=[
                vector
            ],
            metadatas=[
                {
                    "scope": scope,
                    "field": field,
                }
            ],
        )

    except Exception as exc:
        logger.warning(
            "Vector write failed: %s",
            type(exc).__name__,
        )

def find_candidates(
    scope: str,
    vector: list[float],
    limit: int = 6,
    max_distance: float = 0.15,
) -> list[tuple[str, float]]:
    """检索符合距离要求的历史记忆候选项。"""

    if not vector or limit <= 0:
        return []

    try:
        result = _collection().query(
            query_embeddings=[vector],

            where={
                "scope": scope,
            },

            n_results=limit,

            include=[
                "metadatas",
                "distances",
            ],
        )

        candidates = []

        # 将元数据和对应的向量距离组合起来。
        for meta, distance in zip(
            result["metadatas"][0],
            result["distances"][0],
        ):

            field = (meta or {}).get("field")

            # 过滤无效数据和相似度不足的记录。
            if (
                isinstance(field, str)
                and field.startswith("fix_strategy:v1:")
                and distance <= max_distance
            ):
                candidates.append(
                    (field, float(distance))
                )

        # 按距离从小到大排序。
        candidates.sort(
            key=lambda item: item[1]
        )

        return candidates

    except Exception as exc:
        logger.warning(
            "Vector query failed: %s",
            type(exc).__name__,
        )

        return []