import re
from typing import Any

# ═══════════════════════════════════════════════════════════════════
# 分级关键词表（Tier 1=强信号 / Tier 2=中等 / Tier 3=弱信号）
# ═══════════════════════════════════════════════════════════════════

# Tier 1: 高特异性领域词 —— 命中一个就足以分配
# Tier 2: 中等特异性词 —— 需要配合其他信号
# Tier 3: 通用词 —— 单独命中不计分，只做加分项
# exclude: 排除词 —— Skill 含这些词时，明确不应分配给该 Agent

AGENT_KEYWORD_TIERS  = {
    "code-reviewer": {
        "tier1": [
            # 精确 Bug 类型
            "空指针", "null pointer", "null dereference",
            "数组越界", "array index out of bounds", "index out of bounds",
            "类型转换错误", "class cast exception", "type mismatch",
            "资源泄漏", "resource leak", "fd leak", "handle leak",
            "SQL注入", "sql injection", "XSS", "cross site scripting",
            "不安全反序列化", "insecure deserialization",
            "硬编码密码", "hardcoded password", "hardcoded credential",
        ],
        "tier2": [
            "代码审查", "code review", "静态分析", "static analysis",
            "安全漏洞", "security vulnerability", "漏洞扫描",
            "代码质量", "code quality", "lint", "代码规范",
            "bug模式", "bug pattern", "反模式", "anti pattern",
            "语法错误", "syntax error", "编译错误", "compilation error",
            "异常处理不当", "exception misuse", "swallowed exception",
        ],
        "tier3": [
            "审查", "review", "检查", "检测", "check", "detect",
            "安全", "security", "规范", "风格", "style",
        ],
        "exclude": [
            "修复", "fix", "补丁", "patch",  # 属于 fixer
            "生成", "generate",
        ],
    },
    "bug-analyzer": {
        "tier1": [
            "死锁", "deadlock", "活锁", "livelock",
            "竞态条件", "race condition", "数据竞争", "data race",
            "内存泄漏", "memory leak", "OOM", "out of memory",
            "线程安全", "thread safety", "线程不安全", "thread unsafe",
            "缓存一致性问题", "cache coherence", "缓存穿透", "缓存雪崩",
            "循环依赖", "circular dependency",
            "CAS ABA问题", "ABA problem",
            "分布式一致性", "distributed consensus",
        ],
        "tier2": [
            "根因分析", "root cause analysis", "根因", "root cause",
            "影响评估", "impact analysis", "波及范围",
            "并发", "concurrency", "多线程", "multithreading",
            "性能瓶颈", "performance bottleneck", "性能分析",
            "诊断", "diagnose", "诊断工具",
            "调用链分析", "call chain", "堆栈分析", "stack trace",
            "假阳性", "false positive", "误报",
        ],
        "tier3": [
            "分析", "analyze", "分析工具",
            "追溯", "trace", "追踪",
            "分类", "classify", "归类",
            "复杂", "complex", "深层",
        ],
        "exclude": [
            "修复", "fix", "补丁", "patch",  # 属于 fixer
            "测试", "test", "验证", "validate",
        ],
    },
    "code-fixer": {
        "tier1": [
            "空指针修复", "null pointer fix", "null check",
            "死锁修复", "deadlock fix", "deadlock prevention",
            "内存泄漏修复", "memory leak fix",
            "边界检查", "boundary check", "范围检查", "bounds check",
            "防御性编程", "defensive programming", "防御性拷贝",
            "异常处理重构", "exception refactor",
            "资源管理", "resource management", "try-with-resources", "RAII",
        ],
        "tier2": [
            "补丁生成", "patch generation", "代码补丁",
            "修复", "fix", "bug fix", "hotfix",
            "重构", "refactor", "重写", "rewrite",
            "代码生成", "code generation",
            "空安全", "null safety", "optional",
        ],
        "tier3": [
            "补丁", "patch", "修改", "modify", "改", "修",
            "生成", "generate",
            "调整", "adjust", "优化", "optimize",
        ],
        "exclude": [
            "测试", "test", "验证", "validate", "verify",  # 属于 validator
            "检测", "detect", "发现", "扫描",  # 属于 reviewer
        ],
    },
    "test-validator": {
        "tier1": [
            "单元测试", "unit test", "JUnit", "pytest", "testNG",
            "回归测试", "regression test", "回归验证",
            "集成测试", "integration test", "端到端测试", "E2E test",
            "模糊测试", "fuzz testing", "fuzzing",
            "变异测试", "mutation testing",
            "契约测试", "contract test", "PACT",
            "覆盖率验证", "coverage validation",
        ],
        "tier2": [
            "测试用例生成", "test case generation", "测试生成",
            "编译验证", "compile verification", "编译检查",
            "副作用检测", "side effect detection",
            "兼容性测试", "compatibility test",
            "Mock", "stub", "测试替身",
        ],
        "tier3": [
            "验证", "validate", "测试", "test", "确认", "verify",
            "回归", "regression", "编译", "compile",
            "副作用", "side effect", "检查点", "checkpoint",
        ],
        "exclude": [
            "修复", "fix", "补丁", "patch",  # 属于 fixer
            "根因", "root cause",  # 属于 analyzer
        ],
    },
}
# 中英术语映射：中文问题描述能匹配英文 tags
_ZH_EN_MAP = {
    "死锁": "deadlock", "活锁": "livelock",
    "空指针": "null pointer", "空指针异常": "null pointer",
    "并发": "concurrency", "多线程": "multithreading",
    "竞态": "race condition", "竞态条件": "race condition",
    "内存泄漏": "memory leak", "内存溢出": "out of memory",
    "线程安全": "thread safety", "线程不安全": "thread unsafe",
    "缓存穿透": "cache coherence", "缓存雪崩": "cache coherence",
    "循环依赖": "circular dependency",
    "根因": "root cause", "根因分析": "root cause analysis",
    "影响": "impact", "影响评估": "impact analysis",
    "代码审查": "code review", "静态分析": "static analysis",
    "安全漏洞": "security vulnerability", "漏洞": "vulnerability",
    "代码质量": "code quality", "代码规范": "code quality",
    "语法错误": "syntax error",
    "补丁": "patch", "补丁生成": "patch generation",
    "修复": "fix", "重构": "refactor",
    "防御性编程": "defensive programming",
    "异常处理": "exception handling",
    "单元测试": "unit test", "回归": "regression",
    "集成测试": "integration test",
    "副作用": "side effect", "覆盖率": "coverage",
    "诊断": "diagnose", "追溯": "trace", "追踪": "trace",
    "分类": "classify", "归类": "classify",
    "安全": "safety",  # "null pointer safety" → "空指针安全"
    "检查": "check", "检测": "detect",
    "分析": "analysis", "验证": "validate", "测试": "test",
}
DOMAIN = {
    word.lower()
    for tiers in AGENT_KEYWORD_TIERS.values()
    for tier in ("tier1", "tier2")
    for word in tiers[tier]
    if len(word) >= 2
}

def _extract_keywords(text: str) -> set[str]:
    """从中英文混合文本中提取关键词。"""

    text = text.lower()

    # 第一阶段：扫描已知领域关键词。
    words = {
        word
        for word in DOMAIN
        if word in text
    }

    # 第二阶段：补充中英文术语。
    for zh, en in _ZH_EN_MAP.items():

        if zh in text:
            words.update((zh, en))

    # 第三阶段：按照标点符号和空白字符分词。
    tokens = re.split(
        r"[，,、\s。；;：:！!？?.+\-*/=<>()\[\]{}]+",
        text,
    )

    # 排除空字符串和单个字符。
    words.update(
        token
        for token in tokens
        if len(token) > 1
    )

    return words
def _overlap(
    words,
    keywords: set[str],
) -> int:
    """计算候选词与问题关键词的重叠数量。"""

    count = 0

    for word in words:

        word = word.lower().strip()

        if word and any(
            word in keyword or keyword in word
            for keyword in keywords
        ):
            count += 1

    return count
def _resolve_ambiguous(
    problem: str,
    results: list[dict[str, Any]],
    catalog: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], str] | None:
    """对中等语义相似度的候选技能进行二次判定。"""

    # 提取当前问题的关键词。
    keywords = _extract_keywords(problem)

    if not keywords or not results:
        return None

    scores = []

    # 计算每个候选技能的匹配分数。
    for row in results:

        skill = catalog[row["name"]]

        # 拆分技能名称。
        parts = set(
            row["name"]
            .lower()
            .replace("-", " ")
            .replace("_", " ")
            .split()
        )

        # 标签命中数量。
        tags = _overlap(
            skill["tags"],
            keywords,
        )

        # 名称命中数量。
        names = _overlap(
            parts,
            keywords,
        )

        # 描述命中数量。
        desc = _overlap(
            _extract_keywords(skill["description"]),
            keywords,
        )

        total = tags + names + desc

        scores.append(
            (total, tags, names, row)
        )

    # 获取总匹配数量最多的技能。
    total, tags, names, best = max(
        scores,
        key=lambda item: item[0],
    )

    # 强信号：标签命中至少两个，或者名称命中。
    if tags >= 2 or names >= 1:
        return best, "keyword_overlap_strong"

    # 中等信号：标签命中且总命中至少两个。
    if tags >= 1 and total >= 2:
        return best, "keyword_overlap_moderate"

    # 所有信号均未命中。
    if total == 0:
        return best, "keyword_no_overlap"

    # 证据不足，继续保持 ambiguous。
    return None