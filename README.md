# ChatBackend

一个前后端分离的简化聊天系统，支持：
- 多用户注册/登录与 ACL 权限隔离
- 个人多会话 + 标签分类筛选
- 多用户 + 多机器人群聊（邀请制、群主权限）
- WebSocket 流式回复
- AI 调用失败重试与失败落库

重点放在后端业务建模、权限控制、AI 集成稳定性和群聊机器人交互规则。

---

## 1. 项目结构说明

```text
.
├── app
│   ├── api
│   │   ├── auth.py            # 注册/登录
│   │   ├── chats.py           # 会话/消息/标签/群组管理/邀请/WS
│   │   └── deps.py            # JWT 解析与当前用户依赖
│   ├── core
│   │   ├── config.py          # 配置项（DB/AI/日志/历史条数/重试）
│   │   ├── security.py        # 密码哈希、JWT 生成与校验
│   │   └── logging_config.py  # 全局日志（控制台+文件）
│   ├── db
│   │   └── session.py         # SQLAlchemy Async 引擎与会话
│   ├── models
│   │   └── models.py          # ORM 模型与关系
│   ├── schemas
│   │   ├── user.py            # 用户请求/响应 DTO
│   │   └── chat.py            # 会话/消息/标签/邀请 DTO
│   ├── services
│   │   ├── ai_service.py      # AI SDK 调用、流式读取、重试
│   │   ├── chat_service.py    # 机器人回复编排、防循环、历史上下文
│   │   └── ws_manager.py      # 会话级 WebSocket 连接与广播
│   └── main.py                # FastAPI 入口，挂载前端静态资源
├── frontend
│   ├── index.html             # 前端页面
│   ├── css/style.css
│   └── js/app.js              # 前端状态、API 调用、WS 流式渲染
├── schema.sql                 # MySQL 建表、索引、触发器、机器人种子数据
├── requirements.txt
└── README.md
```

---

## 2. 技术栈及版本

### 后端
- Python: `3.14.2`（本地开发环境）
- FastAPI: `0.134.0`
- Uvicorn: `0.41.0`（`uvicorn[standard]`，含 WS 依赖）
- SQLAlchemy: `2.0.47`（Async ORM）
- Pydantic: `2.12.5`
- pydantic-settings: `2.13.1`
- aiomysql: `0.3.2`
- python-jose: `3.5.0`
- passlib: `1.7.4`
- bcrypt: `5.0.0`
- zai-sdk: `0.2.2`
- websockets: `16.0`
- wsproto: `1.3.2`

### 数据库
- MySQL 8.x（推荐）
- 字符集：`utf8mb4`，排序规则：`utf8mb4_unicode_ci`

### 前端
- Vue 3（CDN 版本）
- Axios
- Tailwind CSS
- 原生 WebSocket

---

## 3. API 端点列表及说明

统一前缀：`/api/v1`

### 3.1 认证
- `POST /auth/register`
  - 用户注册（用户名+密码）
- `POST /auth/login`
  - 登录并返回 JWT（Bearer）

### 3.2 会话管理（个人 + 群组）
- `POST /conversations`
  - 创建会话
  - `type=GROUP` 时要求至少 1 个机器人，创建者自动写入 `conversation_members` 为 `OWNER`
- `GET /conversations`
  - 列出当前用户可访问会话（个人会话 + 我参与的群）
  - 支持 `tag` 参数筛选
  - 返回 `my_role`（群内角色）
- `GET /conversations/{conversation_id}`
  - 获取会话详情（含成员与机器人）
- `PATCH /conversations/{conversation_id}`
  - 修改标题（个人会话 owner 或群主）
- `DELETE /conversations/{conversation_id}`
  - 删除会话（个人会话 owner 或群主）

### 3.3 标签
- `POST /conversations/{conversation_id}/tags`
  - 为会话添加标签（按用户维度唯一）

### 3.4 消息
- `GET /conversations/{conversation_id}/messages`
  - 获取历史消息（按时间）
- `POST /conversations/{conversation_id}/messages`
  - 发送用户消息，立即落库并触发机器人异步流式回复

### 3.5 群邀请与成员管理
- `POST /conversations/{conversation_id}/invites`
  - 群主按用户名邀请用户（PENDING）
- `GET /invites/received`
  - 当前用户收到的待处理邀请
- `POST /invites/{invite_id}/accept`
  - 同意邀请并入群
- `POST /invites/{invite_id}/reject`
  - 拒绝邀请
- `DELETE /conversations/{conversation_id}/members/{user_id}`
  - 群主踢人（不可踢自己）
- `POST /conversations/{conversation_id}/leave`
  - 成员退群；群主执行则解散群

### 3.6 群机器人管理
- `GET /bots`
  - 获取可选机器人列表
- `POST /conversations/{conversation_id}/bots`
  - 群主向群组添加机器人（禁止重复添加）

### 3.7 WebSocket（流式）
- `WS /ws/conversations/{conversation_id}?token=...`
  - 会话级实时事件通道
  - 事件类型：
    - `user_message_created`
    - `bot_message_start`
    - `bot_message_chunk`
    - `bot_message_end`
    - `bot_message_error`
    - `conversation_updated`

---

## 4. 数据库 Schema 设计说明

SQL 文件：[`schema.sql`](./schema.sql)

### 4.1 个人会话与消息
- `conversations`
  - `type` 区分 `INDIVIDUAL/GROUP`
  - `user_id` 作为会话创建者/owner
- `messages`
  - `sender_type` + `sender_id` 统一表示用户或机器人消息来源
  - `status` 支持 `SENT/FAILED`，用于 AI 调用失败时一致性标记

### 4.2 标签设计（对话标签/分类）
- `tags(user_id, name)` 唯一，保证标签在用户维度下复用且不冲突
- `conversation_tags(conversation_id, tag_id)` 多对多关联
- 设计考虑：
  - 既支持一个会话多个标签，也支持同一标签复用到多个会话
  - `GET /conversations?tag=` 可直接 join 过滤，查询简单且可扩展

### 4.3 群组成员与权限
- `conversation_members(conversation_id, user_id, role, joined_at)`
  - 主键 `(conversation_id, user_id)`
  - `role` 包含 `OWNER/MEMBER`
- 设计考虑：
  - 将“资源归属（conversations.user_id）”与“群内角色（conversation_members.role）”解耦
  - 便于后续扩展管理员角色、禁言等策略

### 4.4 邀请机制
- `conversation_invites`
  - 记录邀请人、被邀请人、状态流转
- 触发器保证：
  - 同一会话、同一被邀请人同时仅能存在一条 `PENDING`，避免并发重复邀请

### 4.5 群机器人管理
- `bots` 存储机器人预设角色（persona）
- `conversation_bots` 建立群与机器人的多对多
- 设计考虑：
  - 机器人可复用到多个群组
  - 群主可动态增配机器人，不需修改消息结构

---

## 5. 本地启动与运行步骤

### 5.1 环境准备
- Python 3.11+（本地示例使用 3.14）
- MySQL 8.x

### 5.2 创建数据库并导入 Schema
```sql
CREATE DATABASE chat_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```
```bash
mysql -uroot -p chat_db < schema.sql
```

### 5.3 安装依赖
```bash
python -m venv .venv
# Windows
.\.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate

pip install -r requirements.txt
```

### 5.4 配置环境变量（推荐 `.env`）
```env
DATABASE_URL=mysql+aiomysql://root:password@127.0.0.1:3306/chat_db
SECRET_KEY=replace_with_strong_secret
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30

ZHIPU_API_KEY=your_api_key
CHAT_HISTORY_LIMIT=40

AI_MAX_RETRIES=2
AI_RETRY_BASE_DELAY_SECONDS=0.8

LOG_LEVEL=INFO
LOG_FILE=logs/app.log
```

### 5.5 启动服务
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

访问：
- 前端页面：`http://127.0.0.1:8000/`
- OpenAPI：`http://127.0.0.1:8000/docs`
- 健康检查：`http://127.0.0.1:8000/api/health`

---

## 6. 技术选型与核心设计思路

### 6.1 为什么选 FastAPI + Async SQLAlchemy + MySQL + REST + WebSocket

- FastAPI：
  - 类型注解 + Pydantic DTO，接口定义清晰，开发效率高
  - 原生支持 HTTP + WebSocket，适合“消息写入 + 流式推送”混合场景
- Async SQLAlchemy：
  - 数据层模型清晰，便于组织复杂关系（标签、成员、邀请、机器人）
  - 异步 IO 适合并发聊天请求
- MySQL：
  - 关系模型和约束能力强，适合 ACL、邀请状态机、多对多关联
- RESTful API：
  - 对资源建模清晰（conversation/message/tag/member/invite/bot）
  - 前后端职责清楚、易于测试
- WebSocket：
  - 用于 token/chunk 级别实时输出，避免轮询延迟与浪费

### 6.2 “对话标签”实现与考量

- 采用 `tags + conversation_tags` 多对多方案而非冗余 JSON 字段
- 优势：
  - 查询筛选直接 SQL join，性能可控
  - 标签可复用，避免重复文本存储
  - 通过 `(user_id, name)` 唯一约束，避免跨用户冲突与脏数据

### 6.3 “AI API 调用健壮性”实现与考量

实现点：
- 在 `ai_service` 中封装统一流式调用
- 对外部 API 失败做指数退避重试（默认 2 次重试）
- 失败后抛出统一 `AIError`，由 `chat_service` 统一处理

一致性策略：
- 用户消息先落库（保证用户输入不丢）
- 机器人失败时写入 `FAILED` 消息并推送 `bot_message_error`
- 前端可见失败状态，历史记录可追踪

重试策略细节：
- 当尚未输出 chunk 时可重试，避免“半段输出后重试导致重复内容”
- 延迟为 `base * 2^attempt`，简单稳定，便于线上观测

### 6.4 “群组对话”核心逻辑与考量

#### 6.4.1 多机器人交互规则
- 当前策略：随机选取 `k` 个机器人（`1 <= k <= 群内机器人数`）参与回复
- 机器人按串行方式流式输出，前端体验更清晰

#### 6.4.2 防循环机制
- 只允许“用户消息”触发机器人回复
- 机器人消息不会再次触发机器人
- 从触发条件源头阻断机器人相互无限对话

#### 6.4.3 确保回复机制
- 群内存在机器人时，至少会选中 1 个机器人回复
- 即使 AI 调用失败，也会返回失败消息并落库，不会“静默丢失”

#### 6.4.4 权限模型（ACL）
- 群主（OWNER）：删群、改名、邀请、踢人、加机器人
- 成员（MEMBER）：聊天、退群
- 非成员：不可查看群详情/消息/发送消息
- 群主退群策略：解散群（简化状态一致性处理）

### 6.5 历史上下文策略

- 每次回复携带最近 `CHAT_HISTORY_LIMIT` 条消息（默认 40）
- 群聊上下文包含多用户历史，并对说话者加标识
- 在上下文质量与 token 成本之间做平衡，且可配置

---

## 7. 日志与可观测性

- 全局日志统一配置，控制台与文件双输出
- 文件路径：`logs/app.log`
- 覆盖应用日志、WS 广播日志、Uvicorn 访问日志、异常堆栈
- 便于定位：
  - 鉴权失败
  - 群权限校验失败
  - AI 调用失败与重试轨迹
  - WebSocket 连接/广播状态

---


