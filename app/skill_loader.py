import logging
from pathlib import Path
from collections.abc import Awaitable, Callable
from app.skill_persistence import SkillPersistence
from typing import Any
from app.skill_store import (
    compute_checksum,
    split_skill,
    save_new_skill,
    save_skill_update,
)
from app.skill_vectors import search_skill_vectors
from app.skill_resolution import _resolve_ambiguous
from datetime import datetime, timezone
logger = logging.getLogger(__name__)

SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills" / "main"

def record_usage(
    skill: dict[str, Any],
) -> None:
    """记录一次成功的 Skill 正文加载。"""

    # 累计使用次数。
    skill["hit_count"] = skill.get("hit_count", 0) + 1

    # 更新最近使用时间。
    skill["last_hit_at"] = datetime.now(
        timezone.utc
    ).isoformat()

def load_skill_body(
    skill: dict[str, Any],
) -> str | None:
    """根据技能元数据，从磁盘读取正文。"""

    try:
        path = Path(skill["path"])

        if path.is_symlink():
            raise ValueError("Unexpected skill link.")

        # 读取完整 Markdown 文件。
        content = path.read_text(encoding="utf-8")

        # 检查发现技能之后，文件内容是否发生变化。
        if compute_checksum(content) != skill["checksum"]:
            raise ValueError("Skill changed after discovery.")

        # 提取正文。
        _, body = split_skill(content)

        # 空正文不记录使用次数。
        if not body:
            return None

        # 成功加载正文，记录一次使用。
        record_usage(skill)

        return body

    except (OSError, ValueError) as exc:
        logger.warning(
            "Cannot load %s: %s",
            skill["name"],
            exc,
        )

        return None

def load_agent_skills(
    skill_names: list[str],
    catalog: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """按照技能名称，批量加载当前 Agent 需要的正文。"""

    loaded = {}

    for name in dict.fromkeys(skill_names):

        skill = catalog.get(name)

        # 不存在或已经归档的技能不自动加载。
        if skill is None or skill.get("archived_from"):
            continue

        body = load_skill_body(skill)

        if body is not None:
            loaded[name] = body

    return loaded
def calculate_keyword_coverage(
    problem: str,
    skill: dict[str, Any],
) -> float:
    """计算问题关键词在 Skill 元数据中的覆盖率。"""

    keywords = set(problem.casefold().split())

    if not keywords:
        return 0.0

    skill_text = " ".join([
        skill["name"],
        skill["description"],
        *skill["tags"],
    ]).casefold()

    matched_count = sum(
        keyword in skill_text
        for keyword in keywords
    )

    return matched_count / len(keywords)

ToolResult = dict[str, Any]

def build_skill_tools(
    catalog: dict[str, dict[str, Any]],
    username: str | None = None,
    personal_store: SkillPersistence | None = None,
    on_skill_loaded: Callable[
        [dict[str, Any]],
        Awaitable[None]
    ] | None = None,
) -> dict[str, Callable[..., ToolResult | Awaitable[ToolResult]]]:
    """为子 Agent 构建 Skill 查询和加载工具。"""
    loaded_versions: dict[str, str] = {}
    async def publish_skill(
        skill: dict[str, Any],
    ) -> None:
        """更新当前任务的技能目录，并同步个人技能。"""

        name = skill["name"]

        # 获取更新前的技能元数据。
        previous = catalog.get(name, {})

        # 更新技能目录，同时保留已有的使用统计。
        catalog[name] = {
            **skill,
            "editable": True,

            "archived_from": previous.get(
                "archived_from",
                "",
            ),

            "hit_count": previous.get(
                "hit_count",
                0,
            ),

            "last_hit_at": previous.get(
                "last_hit_at",
                "",
            ),
        }

        # 只同步本次发生变化的技能。
        if personal_store is not None:
            await personal_store.sync_all({
                name: catalog[name],
            })

    def list_skills(
        scope: str | None = None,
    ) -> dict[str, Any]:
        """列出可用技能。可选参数 scope 为 main 或 user。"""

        if scope not in (None, "main", "user"):
            return {
                "success": False,
                "error": "scope must be main or user.",
            }

        skills = []

        for skill in catalog.values():

            # 已归档的技能不参与默认列表展示。
            if skill.get("archived_from"):
                continue

            # 根据作用范围过滤。
            if scope is not None and skill["scope"] != scope:
                continue

            skills.append({
                "name": skill["name"],
                "description": skill["description"],
                "tags": skill["tags"],
                "scope": skill["scope"],
            })

        return {
            "success": True,
            "count": len(skills),
            "skills": skills,
        }

    def keyword_search(
            query: str,
            top_k: int = 5,
    ) -> dict[str, Any]:
        """搜索相关技能。参数 query 为搜索关键词，top_k 为返回数量。"""

        if not isinstance(query, str) or not query.strip():
            return {
                "success": False,
                "error": "query must be a non-empty string.",
            }

        if type(top_k) is not int or not 1 <= top_k <= 20:
            return {
                "success": False,
                "error": "top_k must be between 1 and 20.",
            }

        keywords = set(query.casefold().split())
        results = []

        for skill in catalog.values():
            name = skill["name"].casefold()
            description = skill["description"].casefold()
            tags = " ".join(skill["tags"]).casefold()

            score = 0

            for keyword in keywords:
                if keyword in name:
                    score += 3

                if keyword in tags:
                    score += 2

                if keyword in description:
                    score += 1

            if score > 0:
                results.append({
                    "name": skill["name"],
                    "description": skill["description"],
                    "tags": skill["tags"],
                    "scope": skill["scope"],
                    "score": score,
                })

        results.sort(
            key=lambda item: item["score"],
            reverse=True,
        )

        return {
            "success": True,
            "query": query,
            "results": results[:top_k],
        }
    async def search_skills(
        query: str,
        top_k: int = 5,
    ) -> dict[str, Any]:
        """通过语义相似度搜索技能，失败时回退到关键词搜索。"""

        # 校验查询文本。
        if not isinstance(query, str) or not query.strip():
            return {
                "success": False,
                "error": "Invalid query.",
            }

        # 校验返回数量。
        if type(top_k) is not int or not 1 <= top_k <= 20:
            return {
                "success": False,
                "error": "Invalid top_k.",
            }

        # 优先使用语义搜索。
        matches = await search_skill_vectors(
            query,
            top_k,
            catalog,
            personal_store.prefix if personal_store else None,
        )

        # 语义搜索成功。
        if matches:
            return {
                "success": True,
                "query": query,
                "mode": "semantic",
                "results": matches,
            }

        # 没有有效向量结果，回退到关键词搜索。
        result = keyword_search(
            query,
            top_k,
        )

        result["mode"] = "keyword"

        return result

    def decide_create_or_update(
            problem: str,
            results: list[dict[str, Any]],
            top_k: int,
    ) -> dict[str, Any]:
        """根据语义相似度判断应该创建还是更新技能。"""

        # 搜索结果已经按照相似度从高到低排序。
        best = results[0]

        name = best["name"]

        similarity = best["similarity"]

        # 获取完整技能元数据。
        skill = catalog[name]

        target = None
        method = None
        # 情况一：高度相似。
        if similarity >= 0.7:

            # 只有个人技能允许更新。
            if (
                skill["scope"] == "user"
                and skill.get("editable", False)
            ):
                action = "update"

                target = name

                reason = (
                    f"已有技能 {name} 与当前问题的"
                    f"语义相似度达到 {similarity:.1%}，"
                    "建议先阅读技能正文，再判断是否需要补充经验。"
                )

            else:
                action = "ambiguous"

                reason = (
                    f"已有只读技能 {name} 与当前问题高度相似，"
                    "请先阅读并尝试复用该技能。"
                )

        # 情况二：中等相似度，等待进一步判断。
        elif similarity >= 0.3:

            # 默认保持模糊状态。
            action = "ambiguous"

            reason = "当前匹配结果不明确，请阅读候选技能。"

            # 调用关键词二次判定。
            resolved = _resolve_ambiguous(
                problem,
                results[:top_k],
                catalog,
            )

            if resolved is not None:

                # 解包二次判定结果。
                chosen, method = resolved

                name = chosen["name"]

                skill = catalog[name]

                similarity = chosen["similarity"]

                # 所有候选均无关键词重叠。
                if method == "keyword_no_overlap":

                    action = "create"

                    reason = (
                        "二次判定发现候选技能与当前问题"
                        "没有关键词重叠，建议创建新技能。"
                    )

                # 强信号或中等信号，同时具备编辑权限。
                elif (
                        skill["scope"] == "user"
                        and skill.get("editable", False)
                ):

                    action = "update"

                    target = name

                    reason = (
                        f"二次判定发现技能 {name} 与当前问题"
                        "具有明显的关键词重叠，"
                        "建议先阅读正文，再决定是否补充经验。"
                    )

                # 命中了公共技能或固定技能。
                else:
                    reason = (
                        f"二次判定命中只读技能 {name}，"
                        "请尝试阅读并复用该技能。"
                    )

        # 情况三：相似度较低。
        else:

            action = "create"

            reason = (
                f"最高语义相似度仅为 {similarity:.1%}，"
                "建议创建新的技能。"
            )

        return {
            "success": True,
            "mode": "semantic",
            "action": action,
            "reason": reason,
            "target_skill": target,
            "resolve_method": method,
            "top_match_similarity": similarity,
            "candidates": results[:top_k],
        }

    async def recommend_skill_action(
        problem: str,
        top_k: int = 3,
    ) -> dict[str, Any]:
        """判断应该新建还是更新 Skill。参数 problem 为用空格分隔的关键词，top_k 为候选数量。"""

        if not isinstance(problem, str) or not problem.strip():
            return {
                "success": False,
                "error": "problem must be a non-empty string.",
            }

        if type(top_k) is not int or not 1 <= top_k <= 20:
            return {
                "success": False,
                "error": "top_k must be between 1 and 20.",
            }

        # 第一步：优先进行语义搜索。
        search_result = await search_skills(
            query=problem,
            top_k=20,
        )

        if not search_result["success"]:
            return search_result

        results = search_result["results"]

        # 第二步：向量搜索成功，使用语义相似度决策。
        if search_result["mode"] == "semantic" and results:

            decision = decide_create_or_update(
                problem,
                results,
                top_k,
            )

            # 已经推荐更新或需要进一步判断。
            if decision["action"] != "create":
                return decision

            # 记录语义搜索已经召回的技能。
            seen = {
                item["name"]
                for item in results
            }

            # 检查关键词搜索是否发现遗漏的高覆盖率技能。
            fallback = keyword_search(
                problem,
                top_k=20,
            )

            missing = [
                item
                for item in fallback["results"]
                if item["name"] not in seen
                   and calculate_keyword_coverage(
                    problem,
                    item,
                ) >= 0.7
            ]

            # 没有发现遗漏的强匹配候选。
            if not missing:
                return decision

            # 交给下面已有的关键词决策逻辑继续判断。
            results = fallback["results"]

        # 没有任何匹配结果。
        if not results:
            return {
                "success": True,
                "mode": "keyword",
                "action": "create",
                "reason": "没有找到匹配的已有 Skill，建议创建新 Skill。",
                "target_skill": None,
                "candidates": [],
                "top_match_coverage": 0.0,
            }

        # 第三步：计算每个候选的关键词覆盖率。
        candidates = []

        for skill in results:
            coverage = calculate_keyword_coverage(
                problem,
                skill,
            )

            candidates.append({
                "name": skill["name"],
                "description": skill["description"],
                "scope": skill["scope"],
                "coverage": coverage,
                "score": skill["score"],
            })

        # 第四步：优先按覆盖率排序，再按搜索得分排序。
        candidates.sort(
            key=lambda item: (
                item["coverage"],
                item["score"],
            ),
            reverse=True,
        )

        best_match = candidates[0]
        best_coverage = best_match["coverage"]

        keyword_count = len(set(problem.casefold().split()))

        tied = (
            len(candidates) > 1
            and candidates[1]["coverage"] == best_coverage
            and candidates[1]["score"] == best_match["score"]
        )

        # 第五步：根据匹配程度决定下一步。
        if best_coverage < 0.3:
            action = "create"
            target_skill = None
            reason = "现有 Skill 的关键词覆盖率较低，建议新建。"

        elif (
            best_coverage >= 0.7
            and keyword_count >= 2
            and not tied
            and best_match["scope"] == "user"
            and catalog[best_match["name"]].get("editable", False)
        ):
            action = "update"
            target_skill = best_match["name"]
            reason = (
                f"已有 Skill {target_skill} "
                f"覆盖率达到 {best_coverage:.0%}，"
                "建议先阅读正文，再判断是否需要补充。"
            )

        else:
            action = "ambiguous"
            target_skill = None
            reason = "匹配结果尚不明确，请阅读候选 Skill 后进一步判断。"

        return {
            "success": True,
            "mode": "keyword",
            "action": action,
            "reason": reason,
            "target_skill": target_skill,
            "candidates": candidates[:top_k],
            "top_match_coverage": round(best_coverage, 3),
        }
    async def create_skill(
        problem: str,
        name: str,
        description: str,
        body: str,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """创建新技能。参数 problem、name、description、body、tags，其中 tags 可选。"""

        if not username:
            return {
                "success": False,
                "error": "Missing username.",
            }

        if not isinstance(name, str):
            return {
                "success": False,
                "error": "Invalid skill name.",
            }

        if name in catalog:
            return {
                "success": False,
                "error": f"Skill already exists: {name}",
            }

        # 再次检查当前问题是否适合新建技能。
        decision = await recommend_skill_action(problem)

        if not decision.get("success"):
            return decision

        if decision.get("action") != "create":
            return {
                "success": False,
                "error": "Creating a new skill is not recommended.",
                "decision": decision,
            }

        try:
            skill = save_new_skill(
                username=username,
                name=name,
                description=description,
                body=body,
                tags=tags,
            )

        except FileExistsError:
            return {
                "success": False,
                "error": f"Skill already exists: {name}",
            }

        except ValueError as exc:
            return {
                "success": False,
                "error": str(exc),
            }

        except OSError:
            logger.exception("Failed to save skill %s", name)

            return {
                "success": False,
                "error": "Failed to save skill file.",
            }

        # 更新共享目录并同步 Redis。
        await publish_skill(skill)

        logger.info(
            "[SkillTools] Created skill: %s",
            name,
        )

        return {
            "success": True,
            "skill": {
                "name": skill["name"],
                "description": skill["description"],
                "version": skill["version"],
                "scope": skill["scope"],
                "tags": skill["tags"],
            },
        }

    async def load_skill(name: str) -> dict[str, Any]:
        """读取指定技能的完整正文。参数 name 为技能名称。"""

        if not isinstance(name, str) or name not in catalog:
            return {
                "success": False,
                "error": f"Skill not found: {name}",
            }

        skill = catalog[name]

        # 读取正文，同时更新内存中的统计。
        body = load_skill_body(skill)

        if body is None:
            loaded_versions.pop(name, None)

            return {
                "success": False,
                "error": "Skill unavailable or changed.",
            }

        # 成功读取后，将使用记录持久化。
        if on_skill_loaded is not None:
            await on_skill_loaded(skill)

        version = skill.get("version")

        # 记录当前 Agent 已经阅读的版本。
        if skill.get("editable") and isinstance(version, str):
            loaded_versions[name] = version

        return {
            "success": True,
            "name": name,
            "description": skill["description"],
            "content": body,
            "version": version,
            "editable": skill.get("editable", False),
        }
    async def update_skill(
        problem: str,
        name: str,
        addition: str,
    ) -> dict[str, Any]:
        """向已有个人技能追加经验。参数 problem、name、addition，更新前必须调用 load_skill。"""

        if not username:
            return {
                "success": False,
                "error": "Missing username.",
            }

        if not isinstance(name, str) or name not in catalog:
            return {
                "success": False,
                "error": f"Skill not found: {name}",
            }

        skill = catalog[name]

        # 只能修改当前用户自己的技能。
        if not skill.get("editable", False):
            return {
                "success": False,
                "error": "This skill is read-only.",
            }

        # 必须先阅读已有技能。
        if name not in loaded_versions:
            return {
                "success": False,
                "error": "Call load_skill before updating.",
            }

        # 再次确认推荐结果。
        decision = await recommend_skill_action(problem)

        if not decision.get("success"):
            return decision

        if (
            decision.get("action") != "update"
            or decision.get("target_skill") != name
        ):
            return {
                "success": False,
                "error": "Updating this skill is not recommended.",
                "decision": decision,
            }

        try:
            updated_skill = save_skill_update(
                username=username,
                name=name,
                addition=addition,
                expected_version=loaded_versions[name],
            )

        except FileNotFoundError:
            return {
                "success": False,
                "error": "Personal skill file not found.",
            }

        except ValueError as exc:
            return {
                "success": False,
                "error": str(exc),
            }

        except OSError:
            logger.exception("Failed to update skill %s", name)

            return {
                "success": False,
                "error": "Failed to update skill file.",
            }

        # 更新共享目录并同步 Redis。
        await publish_skill(updated_skill)

        # 下次更新之前必须重新阅读。
        loaded_versions.pop(name, None)

        logger.info(
            "[SkillTools] Updated skill: %s, version: %s",
            name,
            updated_skill["version"],
        )

        return {
            "success": True,
            "name": name,
            "version": updated_skill["version"],
            "updated_at": updated_skill["updated_at"],
        }

    return {
        "list_skills": list_skills,
        "search_skills": search_skills,
        "load_skill": load_skill,
        "recommend_skill_action": recommend_skill_action,
        "create_skill": create_skill,
        "update_skill": update_skill,
    }