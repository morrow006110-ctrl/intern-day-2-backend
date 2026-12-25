# ledger-backend · 记账本后端

## 主题与功能范围
记账本后端：提供真实登录鉴权、当前用户查询、退出登录，以及「我的账目」增删查与月度汇总。
技术栈：Python 3.15 + FastAPI + uvicorn + Pydantic + bcrypt + sqlite3（标准库），依赖用 uv 管理。

做：登录、当前用户、退出；新增一笔账目、按月查看本人列表、删除一笔、月度收入/支出/结余汇总。
不做：注册、找回密码、编辑、图表、预算、分类管理、多账户、导出、分页、第三方登录。

## 登录流程与登录状态方案
登录页提交账号密码 → POST /auth/login 校验 → 前端保存 token 进入功能页 →
GET /auth/me 显示当前用户 → 使用记账功能 → POST /auth/logout 退出回登录页。

- 凭证：登录成功返回 secrets.token_urlsafe(32) 随机令牌；sessions 表只存令牌的
  SHA-256 哈希、user_id、expires_at，不存明文。
- 有效期由 SESSION_TTL_MINUTES 控制（默认 120 分钟，自测过期时调小）。
- 受保护接口要求 Authorization: Bearer <token>；未携带、伪造、过期、已退出一律
  401 {"detail":"未登录或登录已失效"}。账号或密码错误统一 401，不区分哪种错。
- 退出删除会话行，旧令牌立即失效。后端独立鉴权，不信任任何前端状态。
- 密码用 bcrypt 哈希存储；日志与响应不输出密码或完整令牌。

## 接口约定（前后端以此为准，/docs 同步可查）
| 方法 | 路径 | 需登录 | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | /health | 否 | — | 200 {"status":"ok"} |
| POST | /auth/login | 否 | {"username","password"} | 200 {"token","user":{"id","username","display_name"}} |
| GET | /auth/me | 是 | — | 200 当前用户对象 |
| POST | /auth/logout | 是 | — | 204 |
| GET | /records?month=YYYY-MM | 是 | — | 200 {"items":[记录],"total":n}（日期倒序） |
| POST | /records | 是 | {"kind","amount","category","date","note"} | 201 单条记录 |
| DELETE | /records/{id} | 是 | — | 204；非本人或不存在 → 404 |
| GET | /records/summary?month=YYYY-MM | 是 | — | 200 {"month","income","expense","balance"} |
| POST | /agent | 是 | AG-UI 运行请求（messages 等） | 200 `text/event-stream`，AG-UI 事件流 |

记录字段：id、kind(income|expense)、amount(>0、两位小数)、category(非空≤20字)、
date(YYYY-MM-DD)、note(可空≤100字)、created_at。字段缺失或格式错误返回 422。
所有 /records 查询强制带 user_id；删他人记录返回 404 而非 403，避免泄露存在性。

`POST /agent` 是 Agent 对话接口，鉴权与 `/auth/me` 完全一致：请求头带
`Authorization: Bearer <token>`，未携带、伪造、过期或已退出的凭证一律 `401`，
且不会建立事件流。回复以 AG-UI 事件流（`text/event-stream`）返回，不是一次性 JSON。

## Agent（Microsoft Agent Framework）

Agent 定义在 `src/ledger_backend/agent.py`，接口挂载在 `src/ledger_backend/agent_api.py`。

- **名称**：`ledger_assistant`
- **用途**：回答当前登录用户自己的收支问题（某月汇总、某月明细）
- **指令**：先取数再作答、禁止编造金额、只读不写、不透露内部信息（完整文本见 `AGENT_INSTRUCTIONS`）
- **能力范围**：三个只读工具
  | 工具 | 作用 | 数据来源 |
  | --- | --- | --- |
  | `get_current_date()` | 服务器当天日期、当前月份与上个月，用于换算「这个月」「上个月」 | 系统时钟（固定东八区） |
  | `query_month_summary(month)` | 某月收入/支出/结余与笔数 | `records` 表，按 `user_id` 过滤 |
  | `list_month_records(month, limit)` | 某月明细，按日期倒序 | 同上 |

  三个工具都只读，没有写操作、没有命令执行、不接触任何外部系统。
  `get_current_date` 不涉及用户数据；另外两个按当前登录用户过滤。

**时间基准**：容器默认 UTC，直接取 `datetime.now()` 会让「本月」在北京时间 0–8 点
算成上个月，因此固定使用 `Asia/Shanghai`（tzdata 缺失时退化为 UTC+8 固定偏移）。

**空消息**：`POST /agent` 收到 `messages` 为空或没有非空用户消息时返回 400 JSON，
不建立事件流。带凭证才会触发该检查，未认证请求仍先由鉴权返回 401。

**用户身份不由模型决定**：工具不接受 `user_id` 参数。当前用户由鉴权后的
`authorization_scope_resolver` 写入 ContextVar，工具直接读该值；模型既看不到也改不了，
未取到身份时工具直接报错而不会退化成查询全部用户。

**模型调用在后端发起**：服务地址、模型名称、密钥只从运行环境读取（见下节），
不写入代码、不写入镜像构建参数、不进入前端环境变量。

### 模型配置

`/agent` 依赖一个 OpenAI 兼容的对话模型，三项配置缺任意一项时接口仍可访问
（鉴权、路由、事件流都正常），但调用模型会返回 `RUN_ERROR` 事件。

| 变量 | 说明 |
| --- | --- |
| `AGENT_MODEL_BASE_URL` | OpenAI 兼容服务地址；留空走官方默认地址 |
| `AGENT_MODEL_NAME` | 模型名称，如 `deepseek-chat`、`qwen-plus` |
| `AGENT_MODEL_API_KEY` | 模型密钥，只放本机 `.env`，不提交、不进镜像、不进前端 |

### 手动验证事件流

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/auth/login \
  -H "Content-Type: application/json" \
  -d "{\"username\":\"demo\",\"password\":\"$DEMO_PASSWORD\"}" | python -c "import sys,json;print(json.load(sys.stdin)['token'])")

# 未登录：401，不建立事件流
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:8000/agent \
  -H "Content-Type: application/json" -d '{"threadId":"t","runId":"r","messages":[]}'

# 已登录：SSE 事件流，逐条打印 data: 行
curl -N -X POST http://localhost:8000/agent \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"threadId":"t-1","runId":"r-1","messages":[{"id":"m1","role":"user","content":"这个月我花了多少钱？"}],"state":{},"tools":[],"context":[],"forwardedProps":{}}'
```

### 实测记录（2026-11-19，OpenAI 兼容模型）

配置好三项 `AGENT_MODEL_*` 后重跑上面第二条命令，事件流依次为：

| 事件 | 实测内容 |
| --- | --- |
| `RUN_STARTED` | `threadId` / `runId` 原样回显 |
| `TOOL_CALL_START` | `query_month_summary` |
| `TOOL_CALL_ARGS` | 逐字拼出 `{"month": "2026-11"}` |
| `TOOL_CALL_RESULT` | `2026-11 汇总：收入 3000.00，支出 25.50，结余 2974.50，共 2 笔` |
| `TEXT_MESSAGE_CONTENT` | 模型依据工具返回值逐字输出回复 |

即「模型 → 工具 → SQLite → 模型」闭环可用，金额来自数据库，不是写死的文案。

## 数据与持久化
SQLite 文件 data/app.db，三表：users（bcrypt 密码哈希）、sessions、records（user_id 外键）。
Compose 用 volume 挂载持久化：容器重建后用户、账目、会话保留；删除 data/app.db
并重新初始化即清空全部数据。

## 练习账号初始化（虚构数据）
cp .env.example .env → 在本机 .env 设置 DEMO_PASSWORD（.env 不提交）→
uv run python -m ledger_backend.init_db 建表并创建账号 demo。
演示用 demo 账号登录；密码不写入源码、Git 历史、截图或 PR。

## 环境变量
- DEMO_PASSWORD：练习账号密码（.env.example 中为占位值 change-me）
- SESSION_TTL_MINUTES：会话有效期，默认 120
- CORS_ORIGINS：放行的前端地址，默认 http://localhost:5173
- DATABASE_PATH：SQLite 路径，默认 data/app.db

## 开发环境与启动
- 开发：VS Code「Reopen in Container」进入开发容器，uv sync 装依赖，
  uv run uvicorn ledger_backend.main:app --reload --host 0.0.0.0 --port 8000
- 独立启动（本仓库根目录）：
  1. `cp .env.example .env`，把 DEMO_PASSWORD 改成自己的练习密码
     （compose 缺该变量会直接报错退出，避免用默认密码起服务）；
  2. `docker compose up --build -d`：容器内自动建表并创建/更新练习账号，无需人工进容器；
  3. `docker compose ps` 应显示 healthy；接口文档 http://localhost:8000/docs 。
  SQLite 与账号数据存放在命名卷 ledger-backend-data，`docker compose down` 后保留。
- 联调方式：浏览器直连宿主机映射端口 http://localhost:8000；CORS 放行
  http://localhost:5173 并处理 OPTIONS 预检。两个仓库是独立 Compose 项目，
  禁止用容器名或容器内 localhost 作为浏览器请求地址。

## 配套仓库与联调版本
- 前端仓库：https://github.com/morrow006110-ctrl/intern-day-2-frontend
- 联调分支：本仓库 feat/agent-chat ／ 前端同名分支

**Runtime 的位置与访问方向**：CopilotKit Runtime 不在本仓库，它是前端仓库里的独立 Node 进程
（`server/runtime.mjs`，宿主 3001）。链路为浏览器 → 前端 5173 → Runtime 3001 → 本服务
`POST /agent` → 模型服务。

两个仓库是两个独立的 Compose 项目，服务名不互通：Runtime 用
`http://host.docker.internal:8000` 访问本服务（走宿主机映射端口），本服务不知道
Runtime 的存在，只对 AG-UI 请求负责。浏览器则直接访问 `http://localhost:8000`，
不使用容器名。

## 验证记录（2026-11-15 实测，全部通过）
环境：前后端分别在自己仓库根目录 `docker compose up --build -d`；
前端 http://localhost:5173 ，后端 http://localhost:8000/docs 。

| 检查项 | 实际操作 | 结果 |
| --- | --- | --- |
| 容器启动 | docker compose config → up --build -d → ps | healthy，GET /health 200 |
| 正常登录 | POST /auth/login demo + .env 中密码 | 200，返回随机令牌与用户信息 |
| 错误密码 | POST /auth/login 故意写错密码 | 401 {"detail":"账号或密码错误"} |
| 空值校验 | POST /auth/login 密码传空串 | 422 字段校验提示 |
| 接口保护 | 不带凭证、伪造凭证调 /auth/me 与 /records | 均 401 {"detail":"未登录或登录已失效"} |
| 自选功能 | POST /records 收入 3000、支出 25.5 | 201；summary income=3000 expense=25.5 balance=2974.5 |
| 金额校验 | POST /records amount=-5 | 422 |
| 删除 | DELETE /records/{id} 后再查汇总 | 204，汇总数字同步变化 |
| 退出登录 | POST /auth/logout 后用旧令牌调 /records、/auth/me | 204；均 401 |
| 凭证过期 | SESSION_TTL_MINUTES=1 重启，登录后等待 70 秒 | 过期前 200，过期后 401 |
| 重启验证 | docker compose down → up -d → 重新登录 | healthy；账目保留在命名卷，旧会话按设计失效 |
| 网络异常 | docker compose stop api 后页面登录 | 前端提示网络异常；start api 后重新登录成功 |

页面截图见 PR「演示截图」；以上接口结果均通过 curl 与页面自动化实测得到。

## 已知问题与限制
仅一个虚构练习账号，无注册；token 存 localStorage（练习可接受，生产应改
HttpOnly Cookie）；使用 Vite 开发服务器演示，非生产部署。
