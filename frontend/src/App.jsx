import { Navigate, Route, Routes } from "react-router-dom"
import { logout } from "./api"
import LoginPage from "./pages/LoginPage"
import Dashboard from "./pages/Dashboard"
import TaskDetail from "./pages/TaskDetail"
import "./App.css"
import { useEffect, useState } from "react"

function App() {
  const [username, setUsername] = useState(() => {
    const token = localStorage.getItem("token")
    return token ? localStorage.getItem("username") : null
  })
    useEffect(() => {
      function handleAuthExpired() {
        setUsername(null)
      }

      window.addEventListener("bugfix:auth-expired", handleAuthExpired)

      return () => {
        window.removeEventListener("bugfix:auth-expired", handleAuthExpired)
      }
    }, [])

  function handleLogin(data) {
    setUsername(data.username)
  }

  function handleLogout() {
    logout()
    setUsername(null)
  }

  if (!username) {
    return <LoginPage onLogin={handleLogin} />
  }

  return (
    <Routes>
      <Route
        path="/"
        element={
          <Dashboard
            username={username}
            onLogout={handleLogout}
          />
        }
      />

      <Route
        path="/task/:taskId"
        element={
          <TaskDetail
            username={username}
            onLogout={handleLogout}
          />
        }
      />

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}

export default App