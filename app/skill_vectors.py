import asyncio
import hashlib
import logging
import os

from functools import lru_cache
from typing import Any

from app.vector_memory import ROOT, embed_problem


logger = logging.getLogger(__name__)

@lru_cache(maxsize=2)
def _collection(
    url: str,
    model: str,
):
    """获取当前 Embedding 服务和模型对应的技能向量集合。"""

    import chromadb
    from chromadb.config import Settings

    client = chromadb.PersistentClient(
        path=str(ROOT / "data" / "skill_chroma"),

        settings=Settings(
            chroma_api_impl="chromadb.api.segment.SegmentAPI",
            anonymized_telemetry=False,
        ),
    )

    # 根据服务地址和模型生成集合标识。
    tag = hashlib.sha256(
        f"{url}\n{model}".encode("utf-8")
    ).hexdigest()[:16]

    return client.get_or_create_collection(
        name=f"skills_v1_{tag}",

        embedding_function=None,

        metadata={
            "hnsw:space": "cosine",
        },
    )
async def sync_skill_vector(
    namespace: str,
    skill: dict[str, Any],
) -> None:
    """将技能名称和描述同步到 ChromaDB。"""

    url = os.getenv(
        "EMBEDDING_API_URL",
        "",
    ).rstrip("/")

    model = os.getenv(
        "EMBEDDING_MODEL",
        "",
    )

    # Embedding 未配置时跳过向量索引。
    if not url or not model or not os.getenv("EMBEDDING_API_KEY"):
        return

    name = skill["name"]

    # 向量文档的唯一标识。
    doc_id = f"{namespace}:{name}"

    # 用于生成 Embedding 的文本。
    text = f"{name}: {skill['description']}"

    try:
        # 获取技能向量集合。
        collection = await asyncio.to_thread(
            _collection,
            url,
            model,
        )

        # 查询已有向量的元数据。
        old = await asyncio.to_thread(
            collection.get,
            ids=[doc_id],
            include=["metadatas"],
        )

        records = old["metadatas"] or []

        # 技能内容没有变化，跳过重复向量化。
        if (
            records
            and records[0].get("checksum") == skill["checksum"]
        ):
            return

        # 调用 Embedding 服务。
        vector = await embed_problem(
            "skill",
            text,
        )

        if not vector:
            logger.warning(
                "No embedding for skill %s",
                name,
            )
            return

        # 新增或更新技能向量。
        await asyncio.to_thread(
            collection.upsert,

            ids=[doc_id],

            embeddings=[vector],

            documents=[text],

            metadatas=[{
                "namespace": namespace,
                "name": name,
                "scope": skill["scope"],
                "checksum": skill["checksum"],
            }],
        )

    except Exception as exc:
        logger.warning(
            "Skill index failed for %s: %s",
            name,
            type(exc).__name__,
        )
async def search_skill_vectors(
    query: str,
    top_k: int,
    catalog: dict[str, dict[str, Any]],
    personal_namespace: str | None,
) -> list[dict[str, Any]]:
    """使用向量相似度搜索当前用户可用的技能。"""

    url = os.getenv(
        "EMBEDDING_API_URL",
        "",
    ).rstrip("/")

    model = os.getenv("EMBEDDING_MODEL", "")

    if not catalog or not url or not model:
        return []

    # 当前用户允许查询的存储空间。
    public = "bugfix:skill:public"

    allowed = [public]

    if personal_namespace:
        allowed.append(personal_namespace)

    try:
        # 1. 将查询文本转换为向量。
        vector = await embed_problem(
            "skill",
            query,
        )

        if not vector:
            return []

        # 2. 获取当前模型对应的向量集合。
        collection = await asyncio.to_thread(
            _collection,
            url,
            model,
        )

        # 3. 获取集合中的向量数量。
        count = await asyncio.to_thread(
            collection.count,
        )

        if not count:
            return []

        # 4. 执行向量相似度搜索。
        result = await asyncio.to_thread(
            collection.query,

            query_embeddings=[vector],

            where={
                "namespace": {
                    "$in": allowed,
                }
            },

            n_results=min(top_k * 2, count),

            include=[
                "metadatas",
                "distances",
            ],
        )

        matches = []

        # 5. 解析搜索结果。
        for meta, distance in zip(
            result["metadatas"][0],
            result["distances"][0],
        ):

            name = meta["name"]

            skill = catalog.get(name)

            # 排除已经不存在的技能。
            if not skill:
                continue

            # 检查技能归属。
            owner = (
                personal_namespace
                if skill["editable"]
                else public
            )

            # 排除错误归属以及过期的向量。
            if (
                meta["namespace"] != owner
                or meta["checksum"] != skill["checksum"]
            ):
                continue

            # 构建返回结果。
            matches.append({
                "name": name,
                "description": skill["description"],
                "tags": skill["tags"],
                "scope": skill["scope"],
                "similarity": 1.0 - float(distance),
            })

        # 6. 按照相似度从高到低排序。
        matches.sort(
            key=lambda item: item["similarity"],
            reverse=True,
        )

        return matches[:top_k]

    except Exception as exc:
        logger.warning(
            "Skill search failed: %s",
            type(exc).__name__,
        )

        return []
