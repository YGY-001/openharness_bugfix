function AgentField({ label, children }) {
  if (children == null || children === "") return null

  return (
    <div className="agent-field">
      <strong>{label}</strong>
      <p>{children}</p>
    </div>
  )
}

export default function ResultsPanel({ task }) {
  const review = task.review_result
  const analysis = task.analysis_result
  const fix = task.fix_result
  const validation = task.validation_result

  return (
    <>
      {review && (
        <section className="task-panel">
          <h2>代码审查结果</h2>

          <AgentField label="审查摘要">{review.summary}</AgentField>
          <AgentField label="代码质量">{review.code_quality}</AgentField>

          <h3>疑似问题</h3>
          {review.bug_candidates?.length > 0 ? (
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
          ) : (
            <p>未发现疑似 Bug。</p>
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

      {analysis && (
        <section className="task-panel">
          <h2>Bug 分析结果</h2>

          <AgentField label="Bug 位置">{analysis.bug_location}</AgentField>
          <AgentField label="Bug 类型">{analysis.bug_type}</AgentField>
          <AgentField label="根因">{analysis.root_cause}</AgentField>
          <AgentField label="修复建议">{analysis.fix_suggestion}</AgentField>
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

          <AgentField label="修复说明">
            {fix.fix_explanation}
          </AgentField>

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

          <AgentField label="模型静态判断">
            {validation.test_passed === true
              ? "通过"
              : validation.test_passed === false
                ? "未通过"
                : "未进行"}
          </AgentField>

          <AgentField label="判断理由">
            {validation.validation_reason}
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
        </section>
      )}
    </>
  )
}