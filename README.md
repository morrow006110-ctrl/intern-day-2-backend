# ledger-backend · 记账本后端 + 久坐活动助手

## 主题与功能范围
同一套后端提供两个模块：原有的「记账本」，以及第五天新增的「久坐活动助手」。
技术栈：Python 3.15 + FastAPI + uvicorn + Pydantic + bcrypt + sqlite3（标准库），依赖用 uv 管理。

记账本：注册、登录、当前用户、退出；新增一笔账目、按月查看本人列表、删除一笔、月度收入/支出/结余汇总。
活动助手：保存工作与可活动时段、生成当天活动安排、完成/推迟/跳过、本周统计、生成并确认安排建议。
不做：找回密码、改密码、编辑账目、图表、预算、真实通知推送、传感器接入、任何医疗建议。

## 登录流程与登录状态方案
注册：登录页切到「注册」→ POST /auth/register 建账号 → 响应直接带令牌，免去再登一次。
登录：登录页提交账号密码 → POST /auth/login 校验 → 前端保存 token 进入功能页 →
GET /auth/me 显示当前用户 → 使用记账功能 → POST /auth/logout 退出回登录页。

- 凭证：登录成功返回 secrets.token_urlsafe(32) 随机令牌；sessions 表只存令牌的
  SHA-256 哈希、user_id、expires_at，不存明文。
- 有效期由 SESSION_TTL_MINUTES 控制（默认 120 分钟，自测过期时调小）。
- 受保护接口要求 Authorization: Bearer <token>；未携带、伪造、过期、已退出一律
  401 {"detail":"未登录或登录已失效"}。账号或密码错误统一 401，不区分哪种错。
- 退出删除会话行，旧令牌立即失效。后端独立鉴权，不信任任何前端状态。
- 密码用 bcrypt 哈希存储；日志与响应不输出密码或完整令牌。
- 注册规则：username 3-32 个字符且不含空格，password 至少 6 位（bcrypt 只取前 72 字节，
  超长直接 422），display_name 留空时用 username；用户名唯一，重复注册返回 409
  {"detail":"该账号已被注册，请换一个"}。注册成功即建会话，响应结构与登录完全一致。

## 接口约定（前后端以此为准，/docs 同步可查）
| 方法 | 路径 | 需登录 | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | /health | 否 | — | 200 {"status":"ok"} |
| POST | /auth/register | 否 | {"username","password","display_name"?} | 201 {"token","user":{...}}；账号重复 409 |
| POST | /auth/login | 否 | {"username","password"} | 200 {"token","user":{"id","username","display_name"}} |
| GET | /auth/me | 是 | — | 200 当前用户对象 |
| POST | /auth/logout | 是 | — | 204 |
| GET | /records?month=YYYY-MM | 是 | — | 200 {"items":[记录],"total":n}（日期倒序） |
| POST | /records | 是 | {"kind","amount","category","date","note"} | 201 单条记录 |
| DELETE | /records/{id} | 是 | — | 204；非本人或不存在 → 404 |
| GET | /records/summary?month=YYYY-MM | 是 | — | 200 {"month","income","expense","balance"} |
| POST | /agent | 是 | AG-UI 运行请求（messages 等） | 200 `text/event-stream`，AG-UI 事件流 |

### 久坐活动助手

| 方法 | 路径 | 需登录 | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | /activities/settings | 是 | — | 200 设置对象；没保存过时返回默认值 |
| PUT | /activities/settings | 是 | 设置对象 | 200 保存后的设置 |
| GET | /activities?date=YYYY-MM-DD | 是 | — | 200 {"date","items":[…],"total"} |
| POST | /activities/generate?date=&count=&overwrite= | 是 | — | 201 当天安排；已有未处理安排时不重复生成 |
| POST | /activities/{id}/complete | 是 | — | 200 单条；已完成/已跳过 → 409 |
| POST | /activities/{id}/postpone | 是 | — | 200 单条（含新时间）；无空档 → 409 |
| POST | /activities/{id}/skip | 是 | {"reason"?} | 200 单条；已完成/已跳过 → 409 |
| GET | /activities/stats/weekly?week_start=YYYY-MM-DD | 是 | — | 200 本周计划/完成/推迟/跳过 + 每日明细 |
| POST | /activities/suggest | 是 | {"date"?,"count"?,"hint"?} | 200 建议列表，只计算不落库 |
| POST | /activities/confirm | 是 | {"date","items":[…] } | 201 保存后的当天安排；违反规则 → 422/409 |

### 助手对话记录

抽屉里的问答会写进后端，不再只存在浏览器内存里；换设备、刷新后仍能取回。

| 方法 | 路径 | 需登录 | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | /conversations?limit=30 | 是 | — | 200 {"items":[…],"total"}，按最近活跃倒序 |
| POST | /conversations | 是 | {"title"?} | 201 会话对象；标题留空时取首条提问 |
| GET | /conversations/{id} | 是 | — | 200 会话 + messages；非本人 → 404 |
| POST | /conversations/{id}/messages | 是 | {"role":"user"\|"assistant","content"} | 201 单条消息；非本人 → 404 |
| DELETE | /conversations/{id} | 是 | — | 204；非本人 → 404 |

- 一轮问答存两条（提问一条、回复一条），按 id 升序即真实顺序；回复只留最终文本，不存工具调用过程与事件流。
- 会话标题取首条提问的前 20 个字，之后不再自动改；单条消息上限 2000 字，空内容返回 422。
- 「不存在」与「不是你的」统一返回 404，避免用状态码探测别人的会话。

设置字段：work_start、work_end、morning_start、morning_end、afternoon_start、afternoon_end、
quiet_start、quiet_end（可空，必须同时给或同时空）、daily_target（1–8）、remind_enabled、
remind_in_work_hours、postpone_default（next_slot|ask），时间统一 `HH:MM`。

活动字段：id、plan_date、activity_type(walk|water|stretch|stand)、title、description、
scheduled_at(`HH:MM`)、status(planned|completed|postponed|skipped)、source(auto|agent)、
postponed_from、skip_reason。

规则（写在 `activity_service.py`，接口层与 Agent 工具共用同一套校验）：

- 可活动时段必须落在工作时段内，免打扰时段可以与它重叠——重叠部分直接从排期里挖掉。
- 生成时按窗口长度比例分配条数，窗口内等距取点，并对齐到 5 分钟。
- 两条活动至少间隔 20 分钟；重新生成时新时间会自动错开已完成的记录。
- 推迟只往后挪，且至少晚 20 分钟；今天过了最后一个可活动时段就返回 409 并说明原因。
- 已完成/已跳过的活动不能重复操作；建议落到免打扰时段时后端直接拒绝，不静默接受。

记录字段：id、kind(income|expense)、amount(>0、两位小数)、category(非空≤20字)、
date(YYYY-MM-DD)、note(可空≤100字)、created_at。字段缺失或格式错误返回 422。
所有 /records 查询强制带 user_id；删他人记录返回 404 而非 403，避免泄露存在性。

`POST /agent` 是 Agent 对话接口，鉴权与 `/auth/me` 完全一致：请求头带
`Authorization: Bearer <token>`，未携带、伪造、过期或已退出的凭证一律 `401`，
且不会建立事件流。回复以 AG-UI 事件流（`text/event-stream`）返回，不是一次性 JSON。

## Agent（Microsoft Agent Framework）

Agent 定义在 `src/ledger_backend/agent.py`，接口挂载在 `src/ledger_backend/agent_api.py`。

- **名称**：`sedentary_assistant`（第五天由 `ledger_assistant` 改名，前端与 Runtime 同步修改）
- **用途**：回答活动安排与设置相关的问题、给出时间建议，同时保留原先的账目查询能力
- **指令**：先取数再作答、禁止编造、只读不写、不提供医疗建议、不透露内部信息（完整文本见 `AGENT_INSTRUCTIONS`）
- **能力范围**：七个只读工具
  | 工具 | 作用 | 数据来源 |
  | --- | --- | --- |
  | `get_current_date()` | 服务器当天日期、当前月份与上个月，用于换算「今天」「这个月」 | 系统时钟（固定东八区） |
  | `get_activity_settings()` | 工作时段、上下下午可活动时段、免打扰、每日次数 | `activity_settings` 表，按 `user_id` 过滤 |
  | `get_weekly_stats(week_start)` | 某周（周一对齐）的计划/完成/跳过/推迟汇总与逐日明细，口径同页面「本周统计」 | `activity_plans` 表，按 `user_id` 过滤 |
  | `list_day_activities(date)` | 某天各条活动的时间与状态 | `activity_plans` 表，按 `user_id` 过滤 |
  | `suggest_activity_times(count)` | 按设置算出今天建议的时间点，返回带 `kind:"activity_suggestion"` 的 JSON（含 `date` 与 `items`），只算不写库 | 同上（只读计算） |
  | `query_month_summary(month)` | 某月收入/支出/结余与笔数 | `records` 表，按 `user_id` 过滤 |
  | `list_month_records(month, limit)` | 某月明细，按日期倒序 | 同上 |

  七个工具都只读，没有写操作、没有命令执行、不接触任何外部系统。
  `get_current_date` 不涉及用户数据；其余按当前登录用户过滤。

**建议 → 确认 → 保存**：`suggest_activity_times` 只产出草稿，返回的 JSON 由前端渲染成
可勾选、可改时间的卡片；用户点「保存选中的 N 条」才会调 `POST /activities/confirm`。
确认接口会逐条重新校验免打扰、可活动时段、与已有安排的间隔，任一不满足即 422 退回，
前端把后端的原话显示在卡片里——模型绕不过这套校验，也无法直接写库。

Agent 指令第 11 条要求把该工具的 JSON 原样放进一个 ```json 代码块（这是全篇唯一允许的
Markdown）。前端两条路取这份数据：优先监听 AG-UI 的 `TOOL_CALL_RESULT` 事件（原样、
不经模型转述），失败才回退解析正文里的代码块，都拿不到就只显示文字。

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
SQLite 文件 data/app.db，七表：users（bcrypt 密码哈希）、sessions、records（账目）、
activity_settings（活动设置，user_id 为主键，一个用户一行）、activity_plans（活动安排与状态）、
agent_conversations（助手会话）、agent_messages（会话里的每条消息，随会话级联删除）。
Compose 用 volume 挂载持久化：容器重建后用户、账目、活动记录、对话记录都保留；删除 data/app.db
并重新初始化即清空全部数据。数据库文件不提交到 Git。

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

## 活动助手验证记录（2026-11-29 实测）

自动化测试：`tests/activity/`，只走 HTTP，不 import 项目代码。

```bash
# 后端已在本机 8000 运行，容器内执行
docker cp tests/activity ledger-backend-api:/tmp/activity-tests
docker exec -e DEMO_PASSWORD=*** ledger-backend-api \
  sh -c "uv pip install -q --python /app/.venv/bin/python pytest httpx && cd /tmp && python -m pytest activity-tests -v"
```

结果：11 条全部通过（0.47s）。覆盖设置往返、时段合法性校验、生成数量与窗口约束、
重复生成幂等、完成/跳过后的状态锁、推迟后移、免打扰拒绝、时间过近拒绝、周统计口径、未登录 401。

手工验收（curl + 无头浏览器截图）：

| 场景 | 结果 |
| --- | --- |
| 设置时段（含免打扰 12:00–14:00） | 200；生成的 4 条落在 11:00 / 14:35 / 15:45 / 16:55，避开午休 |
| 完成一条 | 200，状态 completed；重复调用 409 |
| 跳过一条并记录原因 | 200，状态 skipped，原因随记录保存 |
| 推迟（未来日期） | 200，11:00 → 11:20，`postponed_from` 保留原时间 |
| 推迟（当天时段已过） | 409「这个日期没有更晚的空档了（可活动时段已过去或已排满）」 |
| 建议落在免打扰 | 422「12:30 落在免打扰或不可活动时段」 |
| Agent 提问「今天还有哪些活动没做」 | 调用 `get_current_date` + `list_day_activities`，回答与实际状态一致，并说明自己不能直接修改 |
| Agent 提问「本周完成了几次」 | 调用 `get_current_date` + `get_weekly_stats`，一次取齐整周数据，不再逐天翻七次；数字与「周统计」一致 |
| 周统计 | 计划 4、完成 1、推迟 0、跳过 1，与页面一致 |

页面截图见前端仓库 `docs/screenshots/day-5/`（共 6 张：今日安排、推迟成功、推迟无空档、
时段设置、本周统计、原记账页）。

## UI 元素与后端接口对照

前端没有任何写死的数据：下面每个可操作项都走接口、都落库，改完刷新仍然生效。

| 页面 / 元素 | 用户操作 | 调用接口 | 落到哪张表 |
| --- | --- | --- | --- |
| 登录页 | 输入账号密码登录 | POST /auth/login | users 校验、sessions 新增一行 |
| 登录页 | 打开页面时校验已登录 | GET /auth/me | sessions 校验 |
| 侧栏 | 退出登录 | POST /auth/logout | sessions 删一行 |
| 今日安排 | 切换日期 | GET /activities?date= | activity_plans 按 user_id + plan_date 过滤 |
| 今日安排 | 生成安排 | POST /activities/generate | activity_plans 新增，避开免打扰与已有记录 |
| 今日安排 | 完成 / 推迟 / 今天不方便 | POST /activities/{id}/complete、postpone、skip | activity_plans 改 status 等字段 |
| 时段设置 | 打开页面 | GET /activities/settings | activity_settings；没保存过则返回默认值 |
| 时段设置 | 保存 | PUT /activities/settings | activity_settings upsert |
| 本周统计 | 打开统计 | GET /activities/stats/weekly | activity_plans 聚合，不算新表 |
| 记账本 | 切换月份、看列表 | GET /records?month= 、GET /records/summary | records |
| 记账本 | 记一笔 / 删除 | POST /records、DELETE /records/{id} | records 增删 |
| 助手抽屉 | 提问 | POST /agent（SSE 只读工具取数） | 只读；不改任何业务表 |
| 助手抽屉 | 每轮问答保存 | POST /conversations、POST /conversations/{id}/messages | agent_conversations、agent_messages |

## 助手对话记录验证记录（2026-11-30 实测）

自动化测试：`tests/conversations/`，只走 HTTP，不 import 项目代码。

```bash
docker cp tests ledger-backend-api:/app/tests
docker exec ledger-backend-api sh -c 'cd /app && uv run pytest tests/conversations -q'
```

结果：11 条全部通过（0.61s）。覆盖建会话、标题取首条提问且不被后续提问覆盖、消息顺序与计数、
删除后详情 404 且列表不再出现、空内容 / 超长 / 非法角色 422、未知会话 404、未登录 401。

手工端到端（无头浏览器点真实界面）：

| 场景 | 结果 |
| --- | --- |
| 抽屉里问「本周完成了几次？」 | `GET /conversations` 出现 1 条会话、2 条消息；标题自动变成这个问题 |
| 消息内容 | 提问与回复各一条，回复是模型最终文本（期间的工具调用不落库） |
| 点「新建对话」再问「本周跳过几次？」 | 新增一条独立会话，两轮问答不串 |
| 换设备/刷新后读取 | `GET /conversations/{id}` 取回完整问答，按时间顺序 |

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
