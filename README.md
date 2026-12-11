# 官网入会申请 → 招商线索池同步服务

消费 `membership_application.submitted` 与 `visit_booking.created` 两类事件，把官网入会申请 / 预约到访表单按白名单映射后写入招商线索池，并把 `lead_id` 与同步状态回写到申请单投影；失败按 1 / 5 / 30 分钟重试，最终失败进入死信表，由后台接口人工重试。

技术栈：Python 3.11+、FastAPI、SQLAlchemy 2（async）、Alembic、PostgreSQL 16、httpx、pytest。所有连接串与令牌只从环境变量读取。

## 目录结构

```text
app/
  config.py         环境变量配置
  db.py             异步引擎 / Session 工厂
  models.py         site_lead_sync、site_lead_sync_dead
  mapping.py        事件 -> 线索池字段映射（白名单）
  lead_client.py    POST /api/leads/intake 客户端
  service.py        幂等消费、重试调度、死信、后台重试
  auth.py           员工身份校验接缝（S2-IAM 替换点）
  admin_api.py      GET /failures、POST /{id}/retry
  main.py           FastAPI 应用装配
  consumer.py       单事件消费入口
  worker.py         到期重试轮询入口
mock_lead_pool/     线索池 mock（独立 FastAPI 应用）
alembic/            数据库迁移
tests/              pytest（真实 PostgreSQL 16，独立 schema）
scripts/demo_ac.py  AC1-AC5 端到端演示脚本
```

## 快速开始

1. 安装依赖（Python 3.11+）：

   ```bash
   python -m venv .venv
   . .venv/bin/activate          # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. 配置环境变量（参考 `.env.example`，不要把真实值提交到仓库）：

   | 变量 | 必填 | 说明 |
   | --- | --- | --- |
   | `DATABASE_URL` | 是 | PostgreSQL 16 连接串，使用 `postgresql+psycopg://` 前缀 |
   | `LEAD_POOL_URL` | 是 | 招商线索池服务根地址，不含末尾斜杠 |
   | `SITE_ADMIN_TOKEN` | 是 | 后台员工接口的进程级令牌（S2-IAM 接入前的桩） |
   | `LEAD_POOL_TIMEOUT_SECONDS` | 否 | 调用线索池的超时，默认 5 秒 |
   | `MOCK_LEAD_POOL_PORT` | 否 | 本地 mock 监听端口，默认 8001 |

3. 执行数据库迁移：

   ```bash
   alembic upgrade head
   ```

4. 启动线索池 mock（本地联调）：

   ```bash
   python scripts/run_mock.py
   ```

   等价写法：`uvicorn mock_lead_pool.app:app --port 8001`。随后把 `LEAD_POOL_URL` 指向该 mock 的监听地址（端口 8001）；无需任何外部服务，监听地址可用 `MOCK_LEAD_POOL_HOST` 指定。

   mock 控制接口：`POST /_mock/fail-next?count=4` 让接下来 4 次 intake 返回 503；`POST /_mock/reset` 清空；`GET /_mock/requests` 查看捕获到的原始请求体。

5. 消费一条事件：

   ```bash
   python -m app.consumer path/to/event.json
   ```

6. 启动重试 worker（独立进程）：

   ```bash
   python -m app.worker --interval 5      # 常驻
   python -m app.worker --once            # 只处理当前到期任务
   ```

## 事件契约与字段映射

事件信封：`id`、`type`、`occurred_at`、`org_id`、`site_id`、`data`。业务字段全部在 `data` 中；未列出的字段一律丢弃。

| 线索池字段 | `membership_application.submitted` | `visit_booking.created` | 规则 |
| --- | --- | --- | --- |
| `source` | 常量 `website_join` | 常量 `website_visit` | 事件类型决定 |
| `company_name` | `data.company_name` | 同左 | 必填，去首尾空白 |
| `industry_code` | `data.industry_code` | 同左 | 可选字符串 |
| `contact_name` | `data.contact_name` | 同左 | 必填 |
| `mobile` | `data.mobile` | 同左 | 必填，原样字符串 |
| `interest_types` | `data.interest_types` | 同左 | 数组或逗号分隔字符串；最多 20 项 |
| `expected_seats` | `data.expected_seats` | 同左 | 非负整数；空值不传 |
| `expected_move_in_month` | `data.expected_move_in_month` | 同左 | `YYYY-MM` |
| `utm` | `data.utm` | 同左 | 对象或查询串；只保留 `utm_*` 键 |
| `ref_no` | `data.application_no` | `data.booking_no` | 必填，幂等键 |
| `attachment_ref` | `data.attachment_ref` / `data.attachment.ref` / `data.attachment.id` | 同左，另兼容 `data.floor_plan_ref` | 可选 |
| `followup_note` | 条件附加 | 条件附加 | 重复提交时固定为「官网再次提交」 |

重复提交判定：事件带 `resubmission=true`、`data.is_resubmission=true` 或 `data.submission_seq>1`；或者本地已存在同 `org_id` + 同 `mobile` 的 `synced_to_lead` 记录。命中时请求体附加 `followup_note`，线索池返回的 `is_duplicate=true` 与已有 `lead_id` 会照常回写。

**隐私白名单**：`mapping.py` 只输出上表字段；IP、图形验证码、短信验证码即使出现在事件里也不会进入请求体。可以用 `SENSITIVE_FIELDS` 做防御性断言。

## 状态机、重试与死信

`site_lead_sync` 是申请单 / 预约单的同步投影，`ref_no` 唯一：

| 状态 | 含义 |
| --- | --- |
| `pending` | 刚创建、尚未尝试（瞬时） |
| `synced_to_lead` | 线索池已返回 `lead_id`（新建或判重） |
| `sync_failed` | 最近一次调用失败；若还有重试机会，`next_retry_at` 非空 |

重试节奏：首次失败后 60 秒、再 300 秒、再 1800 秒，共 4 次尝试（1 次首次 + 3 次重试）。`app.worker` 只领取 `status=sync_failed AND next_retry_at <= now` 的行，使用 `FOR UPDATE SKIP LOCKED` 支持多副本。第 4 次失败后写入 `site_lead_sync_dead`，申请单保持 `sync_failed`，`next_retry_at` 清空。

死信表关键列：`ref_no`、`payload_hash`（映射后 JSON 的 canonical sha256）、`last_error`、`retry_count`、`last_tried_at`，另有 `payload` 快照、`status`（`open` / `resolved`）、`resolved_at`。

重试时间由可注入的 `Clock` 提供，测试直接推进时间，不真实等待 30 分钟。

## 后台接口

两个接口都依赖 `require_employee`。当前用 `SITE_ADMIN_TOKEN` 做进程级令牌校验（标准 HTTP 令牌方案）；接入 S2-IAM 时只替换该依赖的内部实现，路由与调用点不变。

```http
GET /api/site-admin/lead-sync/failures?limit=20&offset=0
Authorization: <scheme> $SITE_ADMIN_TOKEN
```

返回 `{items, total, limit, offset}`，`items[]` 含 `id`、`ref_no`、`source`、`company_name`、`last_error`、`retry_count`、`last_tried_at`、`created_at`，按创建时间倒序，只返回 `open` 死信。

```http
POST /api/site-admin/lead-sync/{id}/retry
Authorization: <scheme> $SITE_ADMIN_TOKEN
```

成功返回 `{failure_id, ref_no, lead_id, status, resolved_at}`，同时把申请单改回 `synced_to_lead`、死信置为 `resolved`。死信不存在或已解决返回 404，线索池仍失败返回 502，未登录返回 401。

## 测试

测试需要真实 PostgreSQL 16。连接信息来自 `TEST_DATABASE_URL`，或标准 libpq 变量 `PGHOST`、`PGPORT`、`PGUSER`、`PGPASSWORD`、`PGDATABASE`。每次运行创建独立 schema（`ch3091_test_*`），跑完删除，不会污染其他数据。

```bash
python -m pytest -q          # 18 个测试
python -m pytest -v          # 查看 AC1-AC5 对应用例名
python scripts/demo_ac.py    # AC1-AC5 端到端演示，打印请求体、时间线与死信行
```

Windows 上 `tests/conftest.py` 会自动切换到 selector 事件循环（psycopg 异步连接不支持 Proactor 循环）。

测试覆盖：AC1 成功回写、AC2 四次失败进死信、AC3 恢复后后台重试、AC4 同事件重复消费只发一次请求、AC5 请求体不含 IP / 验证码；另有字段映射、迁移 schema、鉴权与分页用例。

## 对接点

- **S2-CRM 事件总线**：`consume_event(event, service)` 是稳定入口；把 CLI 替换为 Kafka / RabbitMQ 消费者即可。重复投递由 `ref_no` 唯一约束与行锁保证幂等。
- **S2-IAM**：`app/auth.py` 的 `require_employee` 是唯一身份依赖；接入员工会话 / 角色与数据范围校验时替换其内部实现，返回 `Employee` 即可。
- **招商线索池**：真实服务实现 `POST /api/leads/intake`，契约见上表；本服务发送 `Idempotency-Key: <ref_no>`。本地用 `mock_lead_pool` 联调。
- **运维**：web 进程负责消费与两个后台接口；`app.worker` 单独部署，多副本安全；重试节奏固定为 60/300/1800 秒。
- **数据库**：`alembic upgrade head` 建表；业务表含 `id/org_id/site_id/created_at/created_by/updated_at/updated_by/deleted_at`。

## 已知边界

- 事件字段名按本单契约假定；源系统若改字段，只需改 `mapping.py`。
- 员工令牌是单进程桩，不是生产级会话体系；上线前必须接 S2-IAM。
- mock 只用于联调，不具备真实线索池的判重与权限逻辑。
- 所有示例数据均为虚构，仓库不包含客户名称、真实个人信息或密钥。
