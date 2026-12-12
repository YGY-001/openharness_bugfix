import logging
from pathlib import Path
import asyncio
import json
import re
from typing import Any
from app.skill_loader import load_agent_skills
from app.llm_client import call_llm
import yaml
from dataclasses import dataclass
from app.delegation.agent_registry import AgentRegistry
from app.skill_store import USER_SKILLS_DIR, get_user_skill_dir

logger = logging.getLogger(__name__)

# 每组依次是强匹配词、中等匹配词、辅助词。
KEYWORDS = {
    "code-reviewer": (
        ("代码审查", "code review"),
        ("静态检查", "代码质量"),
        ("检查",),
    ),
    "bug-analyzer": (
        ("根因分析", "root cause"),
        ("触发条件", "影响范围"),
        ("分析",),
    ),
    "code-fixer": (
        ("生成补丁", "patch generation"),
        ("最小修改", "修复策略"),
        ("修改",),
    ),
    "test-validator": (
        ("回归测试", "regression test"),
        ("边界用例", "测试用例"),
        ("验证",),
    ),
}
# 每项依次是动作词和领域词。
FALLBACK_SIGNALS = {
    "code-reviewer": (
        ("审查", "发现", "review"),
        ("代码规范", "空值", "null pointer"),
    ),
    "bug-analyzer": (
        ("追溯", "诊断", "定位", "diagnose"),
        ("堆栈", "调用链", "死锁", "stack trace"),
    ),
    "code-fixer": (
        ("修正", "重构", "refactor"),
        ("兼容性", "异常处理", "exception handling"),
    ),
    "test-validator": (
        ("验证", "校验", "verify"),
        ("覆盖率", "单元测试", "pytest"),
    ),
}

@dataclass
class RouteCacheEntry:
    description: str
    tags: tuple[str, ...]
    agent_roles: dict[str, str]
    matched_agents: list[str]


_route_cache: dict[str, RouteCacheEntry] = {}

_route_lock = asyncio.Lock()

def _fallback_match(
    name: str,
    description: str,
    tags: list[str],
    agent_roles: dict[str, str],
) -> list[str]:
    text = f"{name.replace('-', ' ')} {description}".casefold()
    domain_text = " ".join([text, *tags]).casefold()
    scores: dict[str, int] = {}

    for agent, (actions, domain_terms) in FALLBACK_SIGNALS.items():
        if agent not in agent_roles:
            continue

        action_hits = sum(word in text for word in actions)
        domain_hits = sum(word in domain_text for word in domain_terms)
        scores[agent] = 2 * action_hits + 3 * domain_hits

    if not any(scores.values()):
        return ["bug-analyzer"] if "bug-analyzer" in agent_roles else []

    return [max(scores, key=scores.__getitem__)]


async def route_skill(
    name: str,
    description: str,
    tags: list[str],
    agent_roles: dict[str, str],
) -> list[str]:
    if not agent_roles:
        return []

    matched = [
        agent
        for agent in _match_by_keywords(name, description, tags)
        if agent in agent_roles
    ]
    if matched:
        logger.info("Skill %s routed by keywords: %s", name, matched)
        return matched

    matched = await _match_with_llm(name, description, tags, agent_roles)
    if matched:
        logger.info("Skill %s routed by model: %s", name, matched)
        return matched

    matched = _fallback_match(name, description, tags, agent_roles)
    logger.info("Skill %s routed by fallback: %s", name, matched)
    return matched
async def route_skill_cached(
    name: str,
    description: str,
    tags: list[str],
    agent_roles: dict[str, str],
) -> list[str]:
    """优先复用已有路由结果，匹配条件变化时重新路由。"""

    async with _route_lock:
        cached = _route_cache.get(name)

        if (
            cached is not None
            and cached.description == description
            and cached.tags == tuple(tags)
            and cached.agent_roles == agent_roles
        ):
            logger.info(
                "[SkillRouter] Cache hit: %s -> %s",
                name,
                cached.matched_agents,
            )

            return cached.matched_agents.copy()

        matched = await route_skill(
            name,
            description,
            tags,
            agent_roles,
        )

        _route_cache[name] = RouteCacheEntry(
            description=description,
            tags=tuple(tags),
            agent_roles=agent_roles.copy(),
            matched_agents=matched.copy(),
        )

        logger.info(
            "[SkillRouter] Cache updated: %s -> %s",
            name,
            matched,
        )

        return matched
def _match_by_keywords(name: str, description: str, tags: list[str]) -> list[str]:
    text = " ".join([name, description, *tags]).casefold()
    scores: dict[str, int] = {}

    for agent_name, (strong, medium, weak) in KEYWORDS.items():
        score = 3 * sum(word in text for word in strong)
        score += 2 * sum(word in text for word in medium)

        if score > 0:
            score += sum(word in text for word in weak)

        if score >= 3:
            scores[agent_name] = score

    return sorted(scores, key=scores.__getitem__, reverse=True)

async def _match_with_llm(
    name: str,
    description: str,
    tags: list[str],
    agent_roles: dict[str, str],
) -> list[str]:
    routing_input = {
        "skill": {
            "name": name,
            "description": description,
            "tags": tags,
        },
        "available_agents": agent_roles,
    }

    prompt = (
        "根据 Skill 的用途，从 available_agents 中选出最合适的 1 到 2 个角色。"
        "只输出角色名称组成的 JSON 数组，例如 [\"bug-analyzer\"]。"
        "没有合适角色时返回 []。\n\n"
        + json.dumps(routing_input, ensure_ascii=False, indent=2)
    )

    try:
        response = await asyncio.wait_for(
            call_llm(prompt, max_tokens=4000, temperature=0),
            timeout=15,
        )
    except Exception as exc:
        logger.warning("Skill %s model routing failed: %s", name, exc)
        return []

    text = response.strip()
    fenced = re.fullmatch(
        r"```(?:json)?[ \t]*\n(.*?)\n```",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if fenced:
        text = fenced.group(1)

    try:
        selected = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("Skill %s model routing returned invalid JSON", name)
        return []

    if not isinstance(selected, list) or len(selected) > 2:
        return []

    return list(dict.fromkeys(
        agent
        for agent in selected
        if isinstance(agent, str) and agent in agent_roles
    ))

async def load_routed_skills(
    registry: AgentRegistry,
    username: str | None = None,
) -> tuple[
    dict[str, dict[str, str]],
    dict[str, dict[str, Any]],
]:

    agent_roles = {
        definition.name: definition.description
        for definition in registry.list_all()
    }

    assignments: dict[str, dict[str, str]] = {}
    catalog: dict[str, dict[str, Any]] = {}

    # 收集所有 Agent 配置的固定 Skill。
    main_skill_names = {
        skill_name
        for definition in registry.list_all()
        for skill_name in definition.skills
    }

    main_skills = load_agent_skills(sorted(main_skill_names))

    for name, content in main_skills.items():
        catalog[name] = {
            "name": name,
            "description": content[:100],
            "tags": [],
            "scope": "main",
            "content": content,
        }

    # 公共扩展技能。
    skill_paths = sorted(USER_SKILLS_DIR.glob("*.md"))

    # 当前用户创建的技能。
    if username:
        user_dir = get_user_skill_dir(username)

        skill_paths.extend(
            sorted(user_dir.glob("*.md"))
        )

    for path in skill_paths:
        try:
            content = path.read_text(encoding="utf-8").strip()
            if not content.startswith("---\n"):
                continue

            header, separator, body = content[4:].partition("\n---\n")
            if not separator or not body.strip():
                continue

            metadata = yaml.safe_load(header)
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            logger.warning("Cannot load skill %s: %s", path.name, exc)
            continue

        if not isinstance(metadata, dict):
            continue

        name = path.stem
        if metadata.get("name") != name:
            continue

        description = metadata.get("description", "")
        tags = metadata.get("tags", [])
        if not isinstance(description, str) or not isinstance(tags, list):
            continue
        tags = [tag for tag in tags if isinstance(tag, str)]
        # 避免用户技能覆盖同名的固定技能。
        if name in catalog:
            logger.warning("Duplicate skill name: %s", name)
            continue

        catalog[name] = {
            "name": name,
            "description": description,
            "tags": tags,
            "scope": "user",
            "content": body.strip(),
            "version": metadata.get("version"),
            "updated_at": metadata.get("updated_at"),
            "editable": (
                    bool(username)
                    and path.parent == get_user_skill_dir(username)
            ),
        }

        matched = await route_skill_cached(
            name,
            description,
            tags,
            agent_roles,
        )
        for agent_name in matched:
            assignments.setdefault(agent_name, {})[name] = body.strip()

    return assignments,catalog