import { useState } from "react"
import { login, register } from "../api"

export default function LoginPage({ onLogin }) {
  const [mode, setMode] = useState("login")
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [email, setEmail] = useState("")
  const [error, setError] = useState("")
  const [message, setMessage] = useState("")
  const [loading, setLoading] = useState(false)

  const isRegister = mode === "register"

  async function handleSubmit(event) {
    event.preventDefault()
    setError("")
    setMessage("")
    setLoading(true)

    try {
      if (isRegister) {
        await register(
          username.trim(),
          password,
          email.trim() || null,
        )

        setMode("login")
        setPassword("")
        setMessage("注册成功，请登录")
      } else {
        const data = await login(username.trim(), password)
        onLogin(data)
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  function changeMode(nextMode) {
    setMode(nextMode)
    setError("")
    setMessage("")
  }

  return (
    <main className="login-page">
      <section className="login-card">
        <div className="brand-icon">🐛</div>

        <h1>Bugfix Agent</h1>
        <p className="login-subtitle">
          Multi-Agent 智能代码修复系统
        </p>

        <div className="auth-tabs">
          <button
            type="button"
            className={mode === "login" ? "active" : ""}
            onClick={() => changeMode("login")}
          >
            登录
          </button>

          <button
            type="button"
            className={mode === "register" ? "active" : ""}
            onClick={() => changeMode("register")}
          >
            注册
          </button>
        </div>

        {message && <p className="form-message success">{message}</p>}
        {error && <p className="form-message error">{error}</p>}

        <form onSubmit={handleSubmit}>
          <label>
            用户名
            <input
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              minLength={isRegister ? 3 : 1}
              maxLength={32}
              required
            />
          </label>

          {isRegister && (
            <label>
              邮箱（可选）
              <input
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                autoComplete="email"
              />
            </label>
          )}

          <label>
            密码
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete={isRegister ? "new-password" : "current-password"}
              minLength={isRegister ? 8 : 1}
              maxLength={128}
              required
            />
          </label>

          <button className="submit-button" type="submit" disabled={loading}>
            {loading
              ? "请稍候..."
              : isRegister
                ? "创建账号"
                : "登录"}
          </button>
        </form>
      </section>
    </main>
  )
}