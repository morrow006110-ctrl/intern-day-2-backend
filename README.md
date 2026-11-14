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

记录字段：id、kind(income|expense)、amount(>0、两位小数)、category(非空≤20字)、
date(YYYY-MM-DD)、note(可空≤100字)、created_at。字段缺失或格式错误返回 422。
所有 /records 查询强制带 user_id；删他人记录返回 404 而非 403，避免泄露存在性。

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
- 独立启动（本仓库根目录）：docker compose up --build -d，访问 http://localhost:8000/docs
- 联调方式：浏览器直连宿主机映射端口 http://localhost:8000；CORS 放行
  http://localhost:5173 并处理 OPTIONS 预检。两个仓库是独立 Compose 项目，
  禁止用容器名或容器内 localhost 作为浏览器请求地址。

## 配套仓库与联调版本
- 前端仓库：https://github.com/morrow006110-ctrl/ledger-frontend
- 联调分支：本仓库 feat/login-and-custom-feature ／ 前端同名分支

## 验收条件（执行后填结果，未验证不打勾）
- [ ] 未登录访问受保护接口 → 401；伪造 token → 401
- [ ] 错误账号、错误密码、空值 → 统一失败提示
- [ ] 缩短有效期后过期请求 → 401；退出后旧 token → 401
- [ ] 新增一笔 → 列表出现 → 刷新仍在 → 删除生效 → 汇总数字正确
- [ ] 停止后端后操作有清晰失败提示，恢复后可用
- [ ] down 再 up --build 后正常；另一目录克隆本仓库按 README 可复现

## 已知问题与限制
仅一个虚构练习账号，无注册；token 存 localStorage（练习可接受，生产应改
HttpOnly Cookie）；使用 Vite 开发服务器演示，非生产部署。
