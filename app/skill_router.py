import logging
from pathlib import Path
import asyncio
import json
import re
from typing import Any
from app.skill_loader import SKILLS_DIR
from app.llm_client import call_llm
import yaml
from dataclasses import dataclass
from app.delegation.agent_registry import AgentRegistry
from app.skill_store import (
    USER_SKILLS_DIR,
    get_user_skill_dir,
    read_skill_metadata,
)
from copy import deepcopy
from app.skill_persistence import SkillPersistence
from app.skill_resolution import AGENT_KEYWORD_TIERS

logger = logging.getLogger(__name__)
# 动词信号，表示技能希望执行什么操作。
VERB_SIGNALS = {
    "code-reviewer": [
        "review", "审查", "检查",
        "detect", "检测", "发现",
        "扫描", "scan", "find",
    ],

    "bug-analyzer": [
        "analyze", "分析", "诊断",
        "diagnose", "trace", "追溯",
        "定位", "locate", "理解",
        "understand",
    ],

    "code-fixer": [
        "fix", "修复", "修", "改",
        "补丁", "patch", "refactor",
        "重构", "生成", "generate",
    ],

    "test-validator": [
        "test", "测试", "验证",
        "validate", "verify", "确认",
        "compile", "编译",
    ],
}
# 领域信号，表示技能涉及哪个问题领域。
NOUN_SIGNALS = {
    "code-reviewer": [
        "空指针", "null pointer",
        "数组越界", "index out",
        "xss", "sql injection",
        "漏洞", "vulnerability",
        "语法错误", "syntax error",
        "代码规范",
    ],

    "bug-analyzer": [
        "死锁", "deadlock",
        "竞态", "race condition",
        "内存泄漏", "memory leak",
        "并发", "concurrency",
        "性能", "performance",
        "根因", "root cause",
        "调用链", "堆栈",
        "stack trace", "瓶颈",
        "bottleneck",
    ],

    "code-fixer": [
        "防御性", "defensive",
        "null check", "异常处理",
        "exception handling",
        "resource management",
        "资源管理",
    ],

    "test-validator": [
        "单元测试", "unit test",
        "回归", "regression",
        "覆盖率", "coverage",
        "junit", "pytest", "mock",
    ],
}

@dataclass
class MatchResult:
    """Skill 路由匹配结果。"""

    agents: list[str]

    confidence: float

    method: str

    scores: dict[str, int]

    reasoning: str = ""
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
    """LLM 不可用时，根据动词和领域信号推断 Agent。"""

    # 技能名称和描述。
    text = f"{name} {description}".lower()

    # 技能标签。
    tag_text = " ".join(tags).lower()

    scores = {}

    # 仅对当前已注册的 Agent 进行评分。
    for agent in agent_roles:

        verbs = VERB_SIGNALS.get(agent, ())

        nouns = NOUN_SIGNALS.get(agent, ())

        # 动词只匹配名称和描述。
        actions = sum(
            word in text
            for word in verbs
        )

        # 领域词同时匹配名称、描述和标签。
        domains = sum(
            word in text or word in tag_text
            for word in nouns
        )

        # 计算加权得分。
        scores[agent] = (
            2 * actions
            + 3 * domains
        )

    # 完全没有有效信号时，默认选择 Analyzer。
    if not any(scores.values()):

        return (
            ["bug-analyzer"]
            if "bug-analyzer" in agent_roles
            else []
        )

    # 返回得分最高的 Agent。
    return [
        max(scores, key=scores.get)
    ]


async def route_skill(
    name: str,
    description: str,
    tags: list[str],
    agent_roles: dict[str, str],
) -> list[str]:
    """通过分级关键词、LLM 和多信号兜底完成技能路由。"""

    if not agent_roles:
        return []

    # 第一层：分级关键词评分。
    result = _scored_match(
        name,
        description,
        tags,
        agent_roles,
    )

    # 关键词没有匹配成功，或者置信度不足。
    if not result.agents or result.confidence < 0.6:

        # 第二层：大模型匹配。
        agents = await _match_with_llm(
            name,
            description,
            tags,
            agent_roles,
        )

        if agents:
            result = MatchResult(
                agents=agents,
                confidence=0.7,
                method="llm",
                scores=result.scores,
            )

        else:
            # 第三层：多信号兜底。
            agents = _fallback_match(
                name,
                description,
                tags,
                agent_roles,
            )

            result = MatchResult(
                agents=agents,
                confidence=0.4,
                method="fallback",
                scores=result.scores,
            )

    logger.info(
        "Skill %s -> %s",
        name,
        result,
    )

    return result.agents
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
def _scored_match(
    name: str,
    description: str,
    tags: list[str],
    agent_roles: dict[str, str],
) -> MatchResult:
    """根据分级关键词计算每个 Agent 的匹配得分。"""

    # 1. 标准化技能名称。
    normalized = (
        name
        .replace("-", " ")
        .replace("_", " ")
    )

    # 2. 合并技能名称、描述和标签。
    text = " ".join([
        normalized,
        description,
        *tags,
    ]).lower()

    scores = {}

    hits = {}

    # 3. 对每个可用 Agent 进行评分。
    for agent in agent_roles:

        tiers = AGENT_KEYWORD_TIERS.get(
            agent,
            {},
        )

        # 优先检查排除词。
        if any(
            word.lower() in text
            for word in tiers.get("exclude", [])
        ):
            continue

        score = 0

        hits[agent] = []

        # 4. 分级关键词匹配。
        for level, weight in [
            (1, 3),
            (2, 2),
            (3, 1),
        ]:

            # 通用词只有在强、中等关键词命中后才计分。
            if level == 3 and score == 0:
                continue

            for word in tiers.get(f"tier{level}", []):

                if word.lower() in text:

                    score += weight

                    hits[agent].append(
                        f"T{level}:{word}"
                    )

        scores[agent] = score

    # 5. 筛选达到最低分数的 Agent。
    matched = [
        agent
        for agent in scores
        if scores[agent] >= 3
    ]

    # 6. 按照得分从高到低排序。
    matched.sort(
        key=scores.get,
        reverse=True,
    )

    # 没有 Agent 达到最低分数。
    if not matched:
        return MatchResult(
            agents=[],
            confidence=0.0,
            method="none",
            scores=scores,
        )

    # 7. 计算置信度。
    best = matched[0]

    top = scores[best]

    if top >= 8:
        confidence = 0.95

    elif top >= 5:
        confidence = 0.80

    else:
        confidence = 0.65

    # 8. 判断是否命中一级关键词。
    strong = any(
        hit.startswith("T1:")
        for agent in matched
        for hit in hits[agent]
    )

    method = (
        "keyword:tier1"
        if strong
        else "keyword:tier2+tier3"
    )

    # 9. 构建匹配原因。
    reason = (
        f"{best}({top}): "
        + ", ".join(hits[best][:5])
    )

    return MatchResult(
        agents=matched,
        confidence=confidence,
        method=method,
        scores=scores,
        reasoning=reason,
    )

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

    try:
        # 优先尝试解析完整 JSON。
        selected = json.loads(text)

    except json.JSONDecodeError:

        # 查找 JSON 数组的起始位置。
        start = text.find("[")

        if start < 0:
            return []

        try:
            # 从数组起始位置解析一个完整 JSON 值。
            selected, _ = json.JSONDecoder().raw_decode(
                text[start:]
            )

        except json.JSONDecodeError:
            return []

    # 必须返回数组，且最多两个 Agent。
    if not isinstance(selected, list) or len(selected) > 2:
        return []

    # 过滤非法角色，并保持原有顺序去重。
    return list(dict.fromkeys(
        agent
        for agent in selected
        if isinstance(agent, str)
        and agent in agent_roles
    ))

async def discover_skills(
    registry: AgentRegistry,
    username: str | None = None,
    public_catalog: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """发现当前任务可以使用的技能。"""

    # 收集固定技能名称。
    main_skill_names = {
        skill_name
        for definition in registry.list_all()
        for skill_name in definition.skills
    }

    # 尚未恢复公共技能目录，需要扫描本地文件。
    if public_catalog is None:

        catalog = {}

        paths = [
            (path, "main")
            for path in sorted(SKILLS_DIR.glob("*.md"))
            if path.stem in main_skill_names
        ]

        paths.extend(
            (path, "user")
            for path in sorted(USER_SKILLS_DIR.glob("*.md"))
        )

    else:
        # 已经恢复公共目录，直接复制使用。
        catalog = deepcopy(public_catalog)

        paths = []

    # 加入当前用户的个人技能。
    user_dir = get_user_skill_dir(username) if username else None

    if user_dir is not None:
        paths.extend(
            (path, "user")
            for path in sorted(user_dir.glob("*.md"))
        )

    for path, scope in paths:

        name = path.stem

        # 防止同名技能覆盖。
        if name in catalog or (
            scope == "user"
            and name in main_skill_names
        ):
            logger.warning("Duplicate skill name: %s", name)
            continue

        try:
            skill = await asyncio.to_thread(
                read_skill_metadata,
                path,
                scope,
            )

        except (OSError, ValueError, yaml.YAMLError) as exc:
            logger.warning(
                "Cannot read %s: %s",
                path.name,
                exc,
            )
            continue

        # 只有个人技能可以修改。
        skill["editable"] = (
            scope == "user"
            and path.parent == user_dir
        )

        catalog[name] = skill

    return catalog
async def load_routed_skills(
    registry: AgentRegistry,
    username: str | None = None,
    personal_store: SkillPersistence | None = None,
    public_store: SkillPersistence | None = None,
) -> tuple[
    dict[str, list[str]],
    dict[str, dict[str, Any]],
]:
    """发现技能并分配给对应 Agent。"""

    # 复用服务启动时恢复的公共技能目录。
    catalog = await discover_skills(
        registry,
        username,
        registry.public_skills,
    )
    # 从 Redis 刷新公共技能的最新状态。
    if public_store is not None:

        restored_public = await public_store.restore_from_store(
            catalog,
        )

        catalog.update(restored_public)

    # 同步并恢复当前用户的个人技能。
    if personal_store is not None:

        await personal_store.sync_all(catalog)

        restored = await personal_store.restore_from_store(
            catalog,
        )

        catalog.update(restored)

    agent_roles = {
        definition.name: definition.description
        for definition in registry.list_all()
    }

    assignments: dict[str, list[str]] = {}

    for name, skill in catalog.items():

        # 固定技能由 Agent 配置指定。
        if skill["scope"] == "main":
            continue
        # 已归档技能不参与默认动态路由。
        if skill.get("archived_from"):
            continue

        matched = await route_skill_cached(
            name,
            skill["description"],
            skill["tags"],
            agent_roles,
        )

        for agent_name in matched:
            assignments.setdefault(
                agent_name,
                [],
            ).append(name)

    return assignments, catalog