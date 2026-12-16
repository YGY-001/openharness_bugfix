from app.context_compressor import (
    ContextCompressor,
    ContextBudgetError,
    estimate_tokens,
)
import asyncio

from unittest.mock import AsyncMock
from app.redis_memory import ShortTermMemory

def test_context_compressor():

    compressor = ContextCompressor(
        max_tool_tokens=100
    )

    # 测试1：空历史。
    assert compressor.compress([]) == ""

    # 测试2：短消息全部保留。
    history = [
        "第一条消息",
        "第二条消息",
    ]

    result = compressor.compress(history)

    assert result == "第一条消息\n\n第二条消息"

    # 测试3：优先保留最新消息。
    history = [
        "A" * 240,
        "B" * 200,
        "C" * 120,
    ]

    result = compressor.compress(history)

    assert "A" not in result
    assert "B" * 200 in result
    assert "C" * 120 in result

    assert estimate_tokens(result) <= 100

    # 测试4：单条超长消息。
    history = [
        "开头信息" + "中" * 1000 + "结尾信息"
    ]

    result = compressor.compress(history)

    assert "开头信息" in result
    assert "结尾信息" in result
    assert "中间已省略" in result

    assert estimate_tokens(result) <= 100

    # 原始消息仍然完整。
    assert len(history[0]) == 1008

    print("压缩后内容：")
    print(result)

    print("压缩后估算 Token：")
    print(estimate_tokens(result))

    print("PASS: ContextCompressor")

async def test_dynamic_budget():

    compressor = ContextCompressor(
        max_context_tokens=500,
        reserved_output_tokens=100,
        safety_margin=20,
    )

    # 500 - 100 - 20 = 380
    assert compressor.input_limit == 380

    history = [
        "a" * 4000
    ]

    # 第一种情况：用户输入很短。
    short_messages = await compressor.build_messages(
        system="system",
        user="task",
        history=history,
        heading="history",
    )

    # 第二种情况：用户输入很长。
    long_messages = await compressor.build_messages(
        system="system",
        user="task" + "b" * 800,
        history=history,
        heading="history",
    )

    short_tokens = compressor.estimate_messages(
        short_messages
    )

    long_tokens = compressor.estimate_messages(
        long_messages
    )

    # 两次请求都必须保持在估算预算以内。
    assert short_tokens <= 380
    assert long_tokens <= 380

    # 用户输入越长，能够保留的历史消息越少。
    assert (
        long_messages[1]["content"].count("a")
        < short_messages[1]["content"].count("a")
    )

    print("短任务输入 Token：", short_tokens)
    print("长任务输入 Token：", long_tokens)

    # 固定输入本身已经超出预算。
    try:
        await compressor.build_messages(
            system="system",
            user="x" * 2000,
            history=[],
            heading="",
        )

    except ContextBudgetError as exc:
        print("成功捕获预算异常：", exc)

    else:
        raise AssertionError(
            "Expected ContextBudgetError"
        )

    print("PASS: Dynamic context budget")

async def test_summary():

    compressor = ContextCompressor(
        max_tool_tokens=320
    )

    history = [
        "OLD" * 600,
        "LATEST",
    ]

    # 模拟摘要大模型。
    model = AsyncMock(
        return_value="BUG-001"
    )

    async def build(entries):

        return await compressor.build_messages(
            system="system",
            user="task",
            history=entries,
            heading="\nHistory:\n",
            llm=model,
        )

    # 测试1：短历史不应该调用摘要模型。
    await build([
        "short",
        "LATEST",
    ])

    model.assert_not_awaited()

    # 测试2：超长历史应该触发摘要。
    messages = await build(history)

    model.assert_awaited_once()

    content = messages[1]["content"]

    # 确认模型摘要已经进入最终请求。
    assert "BUG-001" in content

    # 确认近期消息完整保留。
    assert "LATEST" in content

    # 确认过长的旧消息没有直接进入最终请求。
    assert "OLD" not in content

    # 最新消息不需要发送给摘要模型。
    assert "LATEST" not in (
        model.await_args.args[0][1]["content"]
    )
    # 测试3：旧历史不变，最近的消息发生变化。
    second = await build([
        history[0],
        "NEWEST",
    ])

    # 仍然只调用过一次摘要模型。
    model.assert_awaited_once()

    # 复用旧摘要。
    assert "BUG-001" in second[1]["content"]

    # 使用最新的近期消息。
    assert "NEWEST" in second[1]["content"]

    assert "LATEST" not in second[1]["content"]

    # 检查压缩统计。
    assert compressor.stats["compressions"] == 2

    assert compressor.stats["summary_calls"] == 1

    assert compressor.stats["cache_hits"] == 1

    assert (
        compressor.stats[
            "estimated_history_tokens_saved"
        ] > 0
    )
    # 测试4：改变旧消息，确保缓存未命中。
    model.side_effect = RuntimeError(
        "mock failure"
    )

    fallback = await build([
        "OTHER" * 600,
        "LATEST",
    ])

    # 确认真的调用了第二次模型。
    assert model.await_count == 2

    # 不应该错误复用之前的摘要。
    assert "BUG-001" not in fallback[1]["content"]

    # 失败的摘要不能写入缓存。
    assert len(compressor.summary_cache) == 1

    # 即使摘要失败，仍然能够取得近期消息。
    assert "LATEST" in fallback[1]["content"]

    # 原始历史没有被修改。
    assert history[0] == "OLD" * 600

    print("摘要压缩结果：")
    print(content)

    print("摘要失败后的兜底结果：")
    print(fallback[1]["content"])

    print("PASS: Summary and fallback")

    print("压缩统计：")
    print(compressor.stats)

async def test_short_memory():

    # 模拟 Redis 客户端。
    client = AsyncMock()

    memory = ShortTermMemory(
        client,
        "alice",
        "s1",
        "p1",
    )

    # 模拟摘要大模型。
    model = AsyncMock(
        return_value="BUG-001"
    )

    async def build(compressor):

        return await compressor.build_messages(
            system="system",
            user="task",
            history=[
                "OLD" * 600,
                "LATEST",
            ],
            heading="\nHistory:\n",
            llm=model,
        )

    # 第一次执行任务。
    first = ContextCompressor(
        max_tool_tokens=320,
        on_summary_saved=memory.save,
    )

    await build(first)

    # 确认成功写入 Redis。
    client.set.assert_awaited_once()

    # 确认过期时间为 3600 秒。
    assert client.set.await_args.kwargs["ex"] == 3600

    # 模拟 Redis 返回之前保存的 JSON 数据。
    client.get.return_value = (
        client.set.await_args.args[1]
    )

    # 模拟程序重启，重新创建压缩器。
    restored = ContextCompressor(
        max_tool_tokens=320,
        summary_cache=await memory.load(),
        on_summary_saved=memory.save,
    )

    messages = await build(restored)

    # 恢复后的摘要应该进入最终消息。
    assert "BUG-001" in messages[1]["content"]

    # 应该成功命中一次缓存。
    assert restored.stats["cache_hits"] == 1

    # 两次执行总共只调用一次大模型。
    model.assert_awaited_once()

    # 命中缓存后没有重复写入 Redis。
    client.set.assert_awaited_once()

    print("PASS: short memory resume")
if __name__ == "__main__":
    test_context_compressor()
    asyncio.run(test_dynamic_budget())

    asyncio.run(test_summary())

    asyncio.run(test_short_memory())