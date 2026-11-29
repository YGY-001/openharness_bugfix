import { useState } from "react"

export default function CodeForm({ onSubmitBug, submitting }) {
  const [code, setCode] = useState("")
  const [language, setLanguage] = useState("java")
  const [description, setDescription] = useState("")
  const [testCase, setTestCase] = useState("")

  async function handleSubmit(event) {
    event.preventDefault()

    const success = await onSubmitBug({
      code,
      language,
      description: description.trim() || null,
      test_case: testCase.trim() || null,
    })

    if (success) {
      setCode("")
      setDescription("")
      setTestCase("")
    }
  }

  return (
    <form className="code-form" onSubmit={handleSubmit}>
      <label>
        编程语言
        <select
          value={language}
          onChange={(event) => setLanguage(event.target.value)}
        >
          <option value="java">Java</option>
          <option value="python">Python</option>
          <option value="javascript">JavaScript</option>
        </select>
      </label>

      <label>
        要检查的代码
        <textarea
          value={code}
          onChange={(event) => setCode(event.target.value)}
          rows={10}
          placeholder="粘贴需要检查的代码"
          required
        />
      </label>

      <label>
        问题描述（可选）
        <textarea
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          rows={3}
          placeholder="描述你发现的问题"
        />
      </label>

      <label>
        测试用例（可选）
        <textarea
          value={testCase}
          onChange={(event) => setTestCase(event.target.value)}
          rows={3}
          placeholder="粘贴测试代码或测试输入"
        />
      </label>

      <button type="submit" disabled={submitting}>
        {submitting ? "正在提交..." : "提交 Bug 任务"}
      </button>
    </form>
  )
}