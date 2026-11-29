const BASE_URL = "/api"

async function request(method, path, body = null) {
  const headers = {}

  if (body !== null) {
    headers["Content-Type"] = "application/json"
  }

  const token = localStorage.getItem("token")
  if (token) {
    headers.Authorization = `Bearer ${token}`
  }

  const response = await fetch(`${BASE_URL}${path}`, {
    method,
    headers,
    ...(body !== null ? { body: JSON.stringify(body) } : {}),
  })

  const data = await response.json().catch(() => null)

  if (!response.ok) {
    throw new Error(data?.detail || `HTTP ${response.status}`)
  }

  return data
}

export async function login(username, password) {
  const data = await request("POST", "/login", {
    username,
    password,
  })

  localStorage.setItem("token", data.token)
  localStorage.setItem("username", data.username)

  return data
}

export function register(username, password, email = null) {
  return request("POST", "/register", {
    username,
    password,
    email,
  })
}

export function getTasks(status = null, limit = 20) {
  const params = new URLSearchParams({ limit: String(limit) })

  if (status) {
    params.set("status", status)
  }

  return request("GET", `/bug/tasks?${params}`)
}

export function getTask(taskId) {
  return request("GET", `/bug/task/${encodeURIComponent(taskId)}`)
}

export function getStats() {
  return request("GET", "/stats")
}

export function getSessions(limit = 20) {
  const params = new URLSearchParams({ limit: String(limit) })
  return request("GET", `/session/list?${params}`)
}

export function resumeSession(sessionId) {
  return request("POST", "/session/resume", {
    session_id: sessionId,
  })
}

export function submitBug(bug) {
  return request("POST", "/bug/submit", bug)
}

export function logout() {
  localStorage.removeItem("token")
  localStorage.removeItem("username")
}