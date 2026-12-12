import logging
import re
from pathlib import Path
from collections.abc import Callable
from typing import Any
from app.skill_store import (
    save_new_skill,
    save_skill_update,
)

logger = logging.getLogger(__name__)

SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills" / "main"


def load_agent_skills(skill_names: list[str]) -> dict[str, str]:
    """按 Agent 配置中的名称读取本地 Skill。"""
    loaded: dict[str, str] = {}

    for name in skill_names:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", name):
            logger.warning("Invalid skill name: %s", name)
            continue

        path = SKILLS_DIR / f"{name}.md"

        try:
            content = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError) as exc:
            logger.warning("Could not load skill %s: %s", name, exc)
            continue

        if content:
            loaded[name] = content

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

def build_skill_tools(
    catalog: dict[str, dict[str, Any]],
    username: str | None = None,
) -> dict[str, Callable[..., dict[str, Any]]]:
    """为子 Agent 构建 Skill 查询和加载工具。"""
    loaded_versions: dict[str, str] = {}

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

    def search_skills(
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

    def recommend_skill_action(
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

        # 第一步：搜索已有技能。
        search_result = search_skills(
            query=problem,
            top_k=20,
        )

        if not search_result["success"]:
            return search_result

        results = search_result["results"]

        # 第二步：没有任何匹配结果。
        if not results:
            return {
                "success": True,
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
            "action": action,
            "reason": reason,
            "target_skill": target_skill,
            "candidates": candidates[:top_k],
            "top_match_coverage": round(best_coverage, 3),
        }
    def create_skill(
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
        decision = recommend_skill_action(problem)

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

        # 更新当前任务共享的技能目录。
        catalog[name] = {
            **skill,
            "editable": True,
        }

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

    def load_skill(name: str) -> dict[str, Any]:
        """读取指定技能的完整正文。参数 name 为技能名称。"""

        if not isinstance(name, str) or name not in catalog:
            return {
                "success": False,
                "error": f"Skill not found: {name}",
            }

        skill = catalog[name]

        version = skill.get("version")

        if skill.get("editable") and isinstance(version, str):
            loaded_versions[name] = version

        return {
            "success": True,
            "name": name,
            "description": skill["description"],
            "content": skill["content"],
            "version": version,
            "editable": skill.get("editable", False),
        }
    def update_skill(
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
        decision = recommend_skill_action(problem)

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

        # 更新当前任务共享的技能目录。
        catalog[name] = {
            **updated_skill,
            "editable": True,
        }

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