# OpenHarness Bugfix Agent

一个受 [openharness-bugfix-agent](https://github.com/shilv520/openharness-bugfix-agent) 启发的学习实现项目。项目使用 FastAPI、LangGraph 和 React 构建多 Agent 代码审查与 Bug 修复流程。

## 功能

- 用户注册、登录和 JWT 身份认证
- 提交代码、编程语言、问题描述和测试用例
- 使用 LangGraph 编排 Planner、Executor、Replanner 工作流
- 使用 Reviewer、Analyzer、Fixer、Validator 分析并尝试修复代码
- 后台执行任务，并通过进度查询接口查看执行状态
- 显示计划步骤、各 Agent 的分析结果、补丁和修复后的代码
- 保存 LangGraph 检查点，并提供会话恢复接口
- 使用 Redis 保存用户和任务数据；Redis 不可用时使用内存存储作为回退

> Validator 对代码进行模型静态判断，不会实际运行提交的代码或测试用例。

## 技术栈

**后端：** Python、FastAPI、LangGraph、httpx、Redis、PyJWT  
**前端：** React、Vite、React Router

## 工作流程

```mermaid
flowchart LR
    Browser["React 前端"] --> API["FastAPI"]
    API --> Background["后台任务"]
    Background --> Planner["Planner"]
    Planner --> Executor["Executor"]
    Executor --> Agents["Reviewer / Analyzer / Fixer / Validator"]
    Agents --> Replanner["Replanner"]
    Replanner -->|"需要调整计划"| Planner
    Replanner -->|"结束"| Result["任务结果"]
    Background --> Store["Redis 或内存任务存储"]
    Background --> Checkpoint["Redis 或本地检查点文件"]
    Browser -->|"轮询任务进度"| API
```

任务提交接口会快速返回 `task_id`，实际的 Agent 工作由 FastAPI 后台任务执行。前端随后读取任务详情接口，刷新进度和结果。

## 项目结构

```text
app/
  agents/             # 各 Agent 的处理逻辑
  main.py             # FastAPI 路由
  planner.py          # 生成执行计划
  executor.py         # 按计划调用 Agent
  replanner.py        # 判断是否需要重新规划
  task_runner.py      # 后台任务、进度更新和状态汇总
  task_store.py       # 用户任务存储
  task_persistence.py # LangGraph 检查点持久化
  schemas.py          # API 请求和响应模型
  auth_security.py    # 密码哈希与 JWT
graph/
  plan_execute.py     # LangGraph 工作流定义
frontend/
  src/
    components/       # 表单、任务历史、进度和结果组件
    pages/            # 登录、Dashboard 和任务详情页
    api.js            # 前端 API 请求封装
```

## 运行要求

- Python 3.10 或更高版本
- Node.js 和 npm
- Redis 可选
- 可调用的 DeepSeek API Key

## 后端启动

在项目根目录运行。

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

打开 `.env`，填写 `DEEPSEEK_API_KEY`。再设置一个随机的 `JWT_SECRET`。可以用下面的命令生成：

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

把生成的值复制到 `.env` 的 `JWT_SECRET` 中。不要把真实的 `.env` 或 API Key 提交到 GitHub。

启动后端：

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

API 文档地址：<http://127.0.0.1:8000/docs>

## 前端启动

在另一个终端运行：

```powershell
cd frontend
npm install
npm run dev
```

打开 Vite 启动后显示的本地地址，通常是 <http://localhost:5173>。开发服务器会通过 `vite.config.js` 把 `/api` 请求代理到 `http://127.0.0.1:8000`。

## Redis 说明

默认连接 `localhost:6379`。Redis 可用时，用户和任务数据保存在 Redis 中；不可用时，用户和任务会回退到进程内存，因此重启后端后这些内存数据会丢失。任务检查点会回退到 `data/task_persistence` 下的本地文件。

## 主要 API

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/health` | 检查 API 状态 |
| `POST` | `/api/register` | 注册用户 |
| `POST` | `/api/login` | 登录并获取 JWT |
| `POST` | `/api/bug/submit` | 提交 Bug 修复任务 |
| `GET` | `/api/bug/tasks` | 查询当前用户的任务，可按状态筛选 |
| `GET` | `/api/bug/task/{task_id}` | 查询任务详情和进度 |
| `GET` | `/api/stats` | 查询当前用户的任务统计 |
| `GET` | `/api/session/list` | 查询会话及是否可恢复 |
| `POST` | `/api/session/resume` | 从检查点恢复会话 |

除健康检查、注册和登录外，其余接口需要在请求中携带登录后取得的 Bearer Token。

## 配置变量

| 变量 | 用途 |
|---|---|
| `DEEPSEEK_API_KEY` | DeepSeek API Key |
| `DEEPSEEK_BASE_URL` | API 基础地址；默认 `https://api.deepseek.com/v1` |
| `DEEPSEEK_MODEL` | 模型名称；默认 `deepseek-chat` |
| `JWT_SECRET` | 签发 JWT 的密钥，必须设置 |
| `JWT_ALGORITHM` | JWT 算法；默认 `HS256` |
| `JWT_EXPIRATION_MINUTES` | JWT 有效分钟数；默认 `60` |
| `REDIS_HOST` | Redis 主机；默认 `localhost` |
| `REDIS_PORT` | Redis 端口；默认 `6379` |

