function AgentField({ label, children }) {
  if (children == null || children === "") return null

  return (
    <div className="agent-field">
      <strong>{label}</strong>
      <p>{children}</p>
    </div>
  )
}

function getAgentOutput(result) {
  return result?.structured_output ?? result
}

function hasAnyField(result, fields) {
  return fields.some((field) => result?.[field] != null)
}

export default function ResultsPanel({ task }) {
  const review = getAgentOutput(task.review_result)
  const analysis = getAgentOutput(task.analysis_result)
  const fix = getAgentOutput(task.fix_result)
  const validation = getAgentOutput(task.validation_result)
  const discussion = task.discussion

  return (
    <>
      {review && (
        <section className="task-panel">
          <h2>代码审查结果</h2>

          <AgentField label="审查摘要">{review.summary}</AgentField>
          <AgentField label="代码质量">{review.code_quality}</AgentField>
          <AgentField label="整体严重程度">{review.severity}</AgentField>
          <AgentField label="下一步建议">{review.recommendation}</AgentField>

          <h3>疑似问题</h3>
          {Array.isArray(review.bug_candidates) &&
          review.bug_candidates.length > 0 ? (
            <ul className="agent-result-list">
              {review.bug_candidates.map((bug, index) => (
                <li className="agent-result-item" key={index}>
                  <strong>{bug.type || "潜在问题"}</strong>
                  <p>位置：{bug.location || "未知"}</p>
                  <p>严重程度：{bug.severity || "未知"}</p>
                  <p>{bug.description || "暂无说明"}</p>
                  {bug.confidence != null && (
                    <p>置信度：{bug.confidence}</p>
                  )}
                </li>
              ))}
            </ul>
          ) : Array.isArray(review.bug_candidates) ? (
            <p>未发现疑似 Bug。</p>
          ) : (
            <p>Reviewer 未返回有效的 bug_candidates 列表。</p>
          )}

          {review.potential_issues?.length > 0 && (
            <>
              <h3>其他关注点</h3>
              <ul className="agent-result-list">
                {review.potential_issues.map((issue, index) => (
                  <li className="agent-result-item" key={index}>
                    {typeof issue === "string"
                      ? issue
                      : JSON.stringify(issue, null, 2)}
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      )}
          {discussion && (
          <section className="task-panel">
            <h2>Reviewer 与 Analyzer 讨论</h2>

            <AgentField label="讨论结论">
              {discussion.agreed ? "达成共识" : "未达成共识"}
            </AgentField>

            <AgentField label="讨论轮数">
              {discussion.rounds}
            </AgentField>

            {discussion.consensus && (
              <>
                <h3>共识内容</h3>
                <pre className="result-block">
                  {discussion.consensus}
                </pre>
              </>
            )}
          </section>
        )}
      {analysis && (
        <section className="task-panel">
          <h2>Bug 分析结果</h2>

          {!hasAnyField(analysis, [
            "confirmed_bugs",
            "false_positives",
            "root_cause_summary",
            "fix_strategy",
          ]) && (
            <p>Analyzer 未返回预期的结构化分析字段。</p>
          )}

          <AgentField label="Bug 位置">{analysis.bug_location}</AgentField>
          <AgentField label="Bug 类型">{analysis.bug_type}</AgentField>
          <AgentField label="根因">
            {analysis.root_cause_summary || analysis.root_cause}
          </AgentField>
          <AgentField label="修复建议">
            {analysis.fix_suggestion ||
              analysis.confirmed_bugs?.[0]?.recommended_fix}
          </AgentField>
          <AgentField label="修复策略">{analysis.fix_strategy}</AgentField>

          {analysis.confidence != null && (
            <AgentField label="置信度">
              {Math.round(analysis.confidence * 100)}%
            </AgentField>
          )}

          {analysis.confirmed_bugs?.length > 0 && (
            <>
              <h3>确认的 Bug</h3>
              <ul className="agent-result-list">
                {analysis.confirmed_bugs.map((bug, index) => (
                  <li className="agent-result-item" key={index}>
                    <strong>
                      {bug.type || "Bug"}：{bug.location || "位置未知"}
                    </strong>
                    <p>{bug.root_cause || "暂无根因说明"}</p>
                    <p>影响范围：{bug.impact_scope || "未说明"}</p>
                    <p>建议修复：{bug.recommended_fix || "未提供"}</p>
                  </li>
                ))}
              </ul>
            </>
          )}

          {analysis.false_positives?.length > 0 && (
            <>
              <h3>排除的问题</h3>
              <ul className="agent-result-list">
                {analysis.false_positives.map((item, index) => (
                  <li className="agent-result-item" key={index}>
                    <strong>{item.location || "位置未知"}</strong>
                    <p>{item.reason || "未提供排除理由"}</p>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      )}

      {fix && (
        <section className="task-panel">
          <h2>修复结果</h2>

          {!hasAnyField(fix, [
            "patch",
            "fixed_code",
            "changes",
            "risk_assessment",
            "fix_explanation",
          ]) && (
            <p>Fixer 未返回预期的结构化修复字段。</p>
          )}

          <AgentField label="修复说明">
            {fix.fix_explanation}
          </AgentField>
          <AgentField label="风险评估">{fix.risk_assessment}</AgentField>

          {fix.changes?.length > 0 && (
            <>
              <h3>变更说明</h3>
              <ul className="agent-result-list">
                {fix.changes.map((change, index) => (
                  <li className="agent-result-item" key={index}>
                    {typeof change === "string"
                      ? change
                      : JSON.stringify(change, null, 2)}
                  </li>
                ))}
              </ul>
            </>
          )}

          {(task.patch || fix.patch) && (
            <>
              <h3>补丁</h3>
              <pre className="result-block">{task.patch || fix.patch}</pre>
            </>
          )}

          {(task.fixed_code || fix.fixed_code) && (
            <>
              <h3>修复后的代码</h3>
              <pre className="result-block">
                {task.fixed_code || fix.fixed_code}
              </pre>
            </>
          )}
        </section>
      )}

      {validation && (
        <section className="task-panel">
          <h2>验证结果</h2>

          {!hasAnyField(validation, [
            "test_passed",
            "bug_results",
            "new_issues",
            "recommendation",
          ]) && (
            <p>Validator 未返回预期的结构化验证字段。</p>
          )}

          <AgentField label="模型静态判断">
            {validation.test_passed === true
              ? "通过"
              : validation.test_passed === false
                ? "未通过"
                : "未进行"}
          </AgentField>

          <AgentField label="判断理由">
            {validation.validation_reason || validation.recommendation}
          </AgentField>

          <AgentField label="是否需要补充测试">
            {validation.additional_tests_needed == null
              ? null
              : validation.additional_tests_needed
                ? "需要"
                : "不需要"}
          </AgentField>

          {validation.potential_side_effects?.length > 0 && (
            <>
              <h3>潜在副作用</h3>
              <ul className="agent-result-list">
                {validation.potential_side_effects.map((item, index) => (
                  <li className="agent-result-item" key={index}>
                    {item}
                  </li>
                ))}
              </ul>
            </>
          )}

          {validation.bug_results?.length > 0 && (
            <>
              <h3>Bug 验证结果</h3>
              <ul className="agent-result-list">
                {validation.bug_results.map((item, index) => (
                  <li className="agent-result-item" key={index}>
                    {typeof item === "string"
                      ? item
                      : JSON.stringify(item, null, 2)}
                  </li>
                ))}
              </ul>
            </>
          )}

          {validation.new_issues?.length > 0 && (
            <>
              <h3>发现的新问题</h3>
              <ul className="agent-result-list">
                {validation.new_issues.map((item, index) => (
                  <li className="agent-result-item" key={index}>
                    {typeof item === "string"
                      ? item
                      : JSON.stringify(item, null, 2)}
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      )}
    </>
  )
}
