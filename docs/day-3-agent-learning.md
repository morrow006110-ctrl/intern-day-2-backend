# 第三天：Agent 交互学习笔记

对应分支 `feat/agent-chat`。后端代码在 `intern-day-2-backend`（Python），前端代码在 `intern-day-2-frontend`（React）。  
文中出现的 `src/AgentPanel.tsx`、`server/runtime.mjs` 都在前端仓库，`src/ledger_backend/agent*.py` 在后端仓库。

## 一、Microsoft Agent Framework 解决什么问题？Agent、模型、工具之间是什么关系？

不用框架的话，这些活得自己干：拼装消息历史、从函数签名生成工具 schema、解析模型返回的工具调用、执行工具、把结果回填到消息里再请求一次、把流式碎片拼回整句。每一件都不难，但每件都得自己维护，模型一换、格式一变就要跟着改。

MAF 把这些收敛成一套对象模型，业务代码只描述"Agent 是谁、能做什么"，剩下的编排交给框架。

三者关系：**模型提供语言能力，工具提供事实，Agent 提供流程**。模型只会按上下文续写，它不知道当前用户是谁、库里有什么数据；工具是后端真实执行的函数，返回的是数据库里的真数字；Agent 把模型客户端、指令、工具集合绑在一起，决定这一次要不要调工具、调哪个。

本次的实际定义（`agent.py`）：`Agent(name="ledger_assistant", instructions=..., client=OpenAIChatCompletionClient(...), tools=[...])`，工具用 `@tool` 装饰，函数名与注释就是给模型看的说明——模型选工具靠的就是这段文字，写含糊了它就会乱调或者不调。

## 二、CopilotKit 在 React 应用中做什么？与自己手写一个聊天输入框有什么区别？

它提供两层东西：前端 SDK（Provider、预置组件、headless hooks）和自己应用服务器里的 Runtime。

手写输入框的难点根本不在界面，在于按完发送之后：不能用 `res.json()` 等一整段，得自己读 `ReadableStream`、按行切 SSE 帧、判断这一段是文本增量还是工具调用、还要处理 401、生成中禁用按钮、失败时保留已输出的内容。手写版通常只处理"一次性字符串回复"，而真实 Agent 返回的是一串事件。

CopilotKit 订阅的就是这串运行事件，逐段合并进消息列表。所以页面上逐字出现是真的增量，不是前端自己 setTimeout 假打字。

本次没用预置的 `<CopilotChat>`，用的是 `CopilotKitProvider` + `useAgent()` 自绘界面：预置组件的排版、英文文案和悬浮 inspector 要覆盖的样式比自己写还多，而且它的 inspect 层会盖住消息。这属于"用了它的事件层，没用它的 UI 层"，不是绕开它。

## 三、AG-UI 是什么？与普通 JSON 接口、HTTP、SSE 是什么关系？

AG-UI 是开放的**事件协议**，规定了"一次运行里会出现哪些事件"：`RUN_STARTED`、`TEXT_MESSAGE_START/CONTENT/END`、`TOOL_CALL_START/ARGS/END/RESULT`、`STATE_DELTA`、`RUN_FINISHED`、`RUN_ERROR` 等约十六种。它只管说什么，不管怎么送。

四者不在同一层：

| 名词    | 处在哪一层         | 干什么                                    |
| ----- | ------------- | -------------------------------------- |
| AG-UI | 应用层协议         | 定义事件类型与字段，约定语义顺序                       |
| JSON  | 序列化格式         | 把每个事件变成字节，不管几个事件、什么时候送                 |
| HTTP  | 传输层           | 一次请求一次响应（这里是长响应）                       |
| SSE   | HTTP 上的一种传输方式 | `text/event-stream`，服务器单向持续写 `data:` 行 |

**协议管内容，传输管通道**，换传输不影响协议。普通 JSON 接口是一问一答、一次成型，中间没有中间态；AG-UI 接口的响应是一条持续写出的流，一个请求对应 N 个事件。

必须讲清的一点：**SSE 不是 WebSocket**。SSE 就是一个普通 HTTP 响应，`Content-Type: text/event-stream`，单向、纯文本、浏览器自带断线重连；WebSocket 要先 `Upgrade` 握手、双向、二进制帧。我们这条链路是浏览器 `POST` 建流、服务器单向写，属于 SSE。旁证：`agent-framework-ag-ui` 的依赖里带着 `sse-starlette`，没有 WebSocket 相关包。

## 四、从用户点击发送到浏览器显示回复，消息经过哪些组件？每个组件收到什么、返回什么？

1. **对话组件**（`AgentPanel.tsx`）：收到用户输入，`agent.addMessage()` 产出一条 user 消息；
2. **CopilotKit 前端核心**：收到消息列表、agentId、threadId，发出带登录头的 `POST /api/copilotkit`；
3. **Vite 代理**：同源转发到 `runtime:3001`，浏览器全程不直连 3001；
4. **CopilotKit Runtime**（`server/runtime.mjs`）：收到请求，先 `GET /auth/me` 校验令牌，通过了才按 agent 名找到注册项，用 `HttpAgent` 向 Python 建流，把事件原样转回浏览器；
5. **FastAPI `/agent`**：收到请求体和 `Authorization`，`authorization_scope_resolver` 再校验一次（后端是唯一鉴权方），把用户写进 ContextVar，然后交给 Agent；
6. **Agent**：调模型；模型要求调工具就执行工具、结果回填、再请求一次模型，可能往返多轮；
7. **AG-UI 适配层**：把运行过程编码成事件，经 SSE 逐条写出并 flush；
8. **前端再收**：读事件、合并增量、重渲染成屏幕上的字。

两个容易漏的点：第 4 到第 5 步是跨容器、跨 Compose 项目的 HTTP 调用；鉴权发生在模型调用**之前**，没通过就根本不会碰模型。

## 五、CopilotKit Runtime 部署在哪、做什么、怎么连 Python Agent？Vite 为什么不能当 Runtime？

Runtime 是**前端仓库里的一个独立 Node 进程**（`server/runtime.mjs`），在 `compose.yaml` 里作为第二个服务跑（`runtime`，宿主 3001）；Python Agent 仍留在后端仓库，两个 Compose 项目彼此独立。

职责三件：接住前端请求、做认证前置与令牌透传、按 agent 名把运行转发给 Python 的 AG-UI 接口，再把事件流回浏览器。Python 那边完全不知道 CopilotKit 存在，它只认 AG-UI。

之所以每请求新建 `HttpAgent`（`agents: ({ request }) => ({...})` 是函数不是对象），是为了从本次请求头取令牌——Runtime 不保存任何令牌，多用户不会串号。

Vite 当不了 Runtime，四个原因：它不是应用服务器，没有"注册一组 Agent、按名字分发"的概念；`server.proxy` 只是逐字节转发，不做协议桥接；Runtime 需要服务端运行环境来跑事件编解码；`vite build` 产物是静态文件，生产上没有 Node 进程可挂。所以本项目是真的多起了一个容器，不是拿 proxy 假装。

## 六、流式回复如何逐步显示？运行开始、文本增量、结束或失败如何被前端识别？

后端边跑边写并 flush，前端每读到一个事件就更新一次状态，两边都不缓存，字才是一段段长出来的。三处都不能出错：后端及时 flush、中间代理不缓冲（否则攒到结束一次性吐出）、前端用 `ReadableStream` 逐块读而不是 `res.json()`。

识别靠事件类型：

| 事件                     | 前端做什么                 |
| ---------------------- | --------------------- |
| `RUN_STARTED`          | 记下 runId，置为运行中，禁用重复发送 |
| `TEXT_MESSAGE_CONTENT` | 把 delta 追加到当前消息，触发重渲染 |
| `TOOL_CALL_*`          | 显示"正在查询"之类的中间态        |
| `RUN_FINISHED`         | 收起 loading，允许下一次发送    |
| `RUN_ERROR`            | 提示失败，保留已经输出的内容，可重试    |

失败要分两个时机，处理完全不同：**建流之前**被拒是普通 HTTP 401，清凭证回登录页；**流已经开始之后**出错没有状态码可用，只能靠 `RUN_ERROR` 或连接中断判断。

## 七、登录凭证和模型 API Key 分别由谁保存、发给谁？为什么模型密钥不能放进浏览器？

模型 Key 只存在后端环境变量里，只由后端进程读，只发往模型服务商，不发给浏览器、不发给 Runtime、不进聊天消息，也不能写进镜像构建参数（`docker history` 能看到）。

不能放前端的理由很具体：Vite 的 `VITE_` 变量在构建时被文本替换进 bundle，`dist` 里 `grep` 就能搜到；DevTools 的 Network 面板也能看到每个请求。泄露的后果是用你的额度、记在你的账单上，而且换 Key 之前它一直是有效的。

登录 token 相反：浏览器 `localStorage` 存（键名 `ledger.token`），请求带 `Authorization: Bearer`，后端查 `sessions` 表校验，过期统一 401。经 Runtime 时必须**原样透传**这个头——不能换成管理员凭证代所有用户请求，也不能塞进 prompt 让模型转述。后端只认 token，不认前端传来的 `user_id`。

## 八、对话上下文来自哪里？登录会话与 thread/run 标识有什么区别？退出或换账号怎么处理？

上下文来自消息列表，不来自模型。模型本身无状态，第二轮还记得第一轮，是因为前端把历史一起带上来了。本次不存服务端历史，刷新页面就是新会话。

三种标识各管一件事：

| 标识         | 回答什么    | 能不能当凭证    |
| ---------- | ------- | --------- |
| 登录 token   | 你是谁     | 能，唯一能当凭证的 |
| `threadId` | 这是哪一段对话 | 不能，只是关联标识 |
| `runId`    | 这是第几次执行 | 不能        |

AG-UI 官方把 thread ID 定位成关联标识，而不是认证边界——拿到别人的 threadId 不应该能读到别人的对话。

退出或换账号要做四件事：清 token、清空消息列表、**重置 threadId**、后端删 `sessions` 记录。第三件最容易漏：不清 threadId，下一个账号第一句话就带着上一个账号的会话标识过去，今天看不出问题，一旦以后开了服务端历史，这就是串号的入口。

## 九、今天实际使用的版本

后端（`pyproject.toml` / `uv.lock`，容器内实测）：

| 组件                       | 版本      | 说明                                                           |
| ------------------------ | ------- | ------------------------------------------------------------ |
| Python                   | 3.15.2  | 镜像 `mcr.microsoft.com/devcontainers/python:3-3.15-bookworm`  |
| `fastapi`                | 0.162.7 | 声明 `>=0.121.0,<0.163.0`，原环境 0.163.0 超出适配包上界，降版               |
| `agent-framework-core`   | 1.26.0  | 提供 `Agent`、`@tool`                                           |
| `agent-framework-ag-ui`  | 1.8.1   | 官方 FastAPI / AG-UI 适配，`add_agent_framework_fastapi_endpoint` |
| `agent-framework-openai` | 1.18.2  | 模型客户端，核心包不含                                                  |
| `ag-ui-protocol`         | 0.1.22  | 间接依赖，事件类型定义                                                  |

前端（`package.json`）：

| 组件                       | 版本     | 说明                                              |
| ------------------------ | ------ | ----------------------------------------------- |
| React                    | 19.3.1 |                                                 |
| `@copilotkit/react-core` | 1.89.0 | Provider 与 hooks，v2 API 在 `/v2` 子路径             |
| `@copilotkit/runtime`    | 1.89.0 | Runtime 与 `createCopilotNodeListener`           |
| `@ag-ui/client`          | 1.0.5  | `HttpAgent` 来自这里                                |
| Vite                     | 8.3.6  | 开发服务器与代理                                        |
| pnpm                     | 12     | 基础镜像 `ghcr.io/bare-devcontainer/pnpm:12-trixie` |

## 十、参考链接

- Microsoft Agent Framework 仓库：<https://github.com/microsoft/agent-framework>
- AG-UI 协议文档：<https://docs.ag-ui.com/>
- CopilotKit 文档：<https://docs.copilotkit.ai/>
- CopilotKit 接入 Microsoft Agent Framework：<https://docs.copilotkit.ai/microsoft-agent-framework>
- MDN，Server-sent events：<https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events>

## 十一、读完之后仍不完全理解的三个问题

1. **CopilotKit 1.89 同时暴露 v1 与 v2 两套 API，边界在哪。** 文档只写了 v2 挂在 `/v2` 子路径、推荐用 `useAgent`，但没讲清两套混用时状态会不会互相看不见。我这次全程只用了 v2，等于绕开了这个问题，不是解决了它。
2. **共享状态（`state` / `STATE_DELTA`）的可信边界。** 这次只用了消息流，`state` 一直传空对象。如果以后让 Agent 直接改页面的筛选条件，前端能写 state、Agent 也能写 state，那么后端要不要对 Agent 写回的值再校验一次？文档没说，我倾向于"凡是影响后端的字段都要重校验"，但没有实证。
3. **Runtime 每请求新建 `HttpAgent` 的实际开销。** 逻辑上最安全——不共享令牌，不会串号；但没有找到官方关于连接复用与并发上限的说明，单用户演示看不出差别，多人同时用时会不会成为瓶颈，只能自己压测才知道。

## 十二、一个靠调试才弄懂的细节

**pnpm 12 把 `onlyBuiltDependencies` 改名成了 `allowBuilds`，而且不认识旧键名时不会报错。**

前端镜像构建时 `pnpm install` 直接失败，提示某个依赖的 postinstall 脚本被策略拦截。我一开始按记忆在 `package.json` 里写了 `pnpm.onlyBuiltDependencies`，构建依旧失败，但报错信息里完全没提这个键，看起来像是配置根本没被读到。

真实原因有两层：一是 pnpm 12 的键名已经是 `allowBuilds`，旧键名写上去不生效也不报错，属于静默失效；二是就算写对了，`Dockerfile` 只 `COPY` 了 `package.json` 和锁文件，没带 `pnpm-workspace.yaml`，而这个策略要放在 workspace 文件里才能进镜像——配置在镜像外面，等于没写。

最后是补 `COPY pnpm-workspace.yaml`，并在文件里显式给 `esbuild` 放行、给 `@scarf/scarf` 禁掉，构建才通过。

这件事的教训不是记住键名，而是：**在容器里构建时，"配置写对了"和"配置进得去镜像"是两件事**，静默失效比直接报错更难查，因为报错指向的那一层根本不是问题所在。
