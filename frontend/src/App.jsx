import { useState } from "react"
import { logout } from "./api"
import LoginPage from "./pages/LoginPage"
import "./App.css"
import Dashboard from "./pages/Dashboard"

function App() {
  const [username, setUsername] = useState(() => {
    const token = localStorage.getItem("token")
    return token ? localStorage.getItem("username") : null
  })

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

  return <Dashboard username={username} onLogout={handleLogout} />

}

export default App