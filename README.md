# AuditFlow

面向企业财务报销场景的 **多模态审核智能体**：账号登录与组织权限 + 单 Decision Agent + 确定性状态机 + Verifier 两层校验 + 多级人工审批 + 副作用幂等网关。

> 核心问题不是「让多个 Agent 互相讨论」，而是：在高风险副作用、合规要求和不确定输入下，如何让 Agent 可靠完成业务流程，并留下可审计、可回放、可评测的证据链。

## 角色与权限

身份来自账号登录，角色与组织关系由管理员在「成员管理」中分配，前端不提供角色切换。

| 角色 | 页面名称 | 主要权限 |
|---|---|---|
| employee | 员工 | 创建、查看自己的报销单，补充材料，查看进度 |
| manager | 部门主管 | 审批本部门员工的单据，不能审批自己 |
| reviewer | 财务 | 财务复核与最终批准入账，可查看全部待办 |
| admin | 管理员 | 成员与部门配置、兜底审批、评测工具 |

### 多级审批

案件通过规则与模型审核后进入 `WAITING_APPROVAL`，按组织关系与制度金额档位自动生成审批链：

| 金额档位 | 审批角色序列 |
|---|---|
| ≤ 1 万 | 部门主管 → 财务复核 |
| 1–5 万 | 部门主管 → 财务复核 → 分管副总 |
| 5–20 万 | 部门主管 → 财务复核 → 分管副总 → 总经理 |
| > 20 万 | 上述四级 → 管理员（代表办公会）兜底 |

- 部门主管优先取员工直属主管，其次部门主管，且不能是提交人本人；高风险案件即使金额较低也会加入财务复核
- 档位与角色序列可通过 `APPROVAL_MATRIX_JSON` 覆盖，不写死在代码里
- 审批时效：步骤创建时写入应完成时间（默认 2 个工作日），超时 3 个工作日自动升级到下一级，末级超时追加管理员兜底
- 非最后一级批准后案件仍停留 `WAITING_APPROVAL`，接口返回下一级处理人；最后一级批准才创建执行待办并提交 ERP
- 驳回终结案件，要求补件进入 `NEEDS_INFO` 并作废旧审批步骤；查不到组织信息的历史数据退化为财务单步审批

---

## 流程一览

```
员工提交报销
    │
    ▼
文档上传 → 多模态抽取（字段/置信度/OCR）
    │
    ▼
证据就绪 → 混合检索（BM25 + bge-m3 向量，pgvector HNSW 索引 + RRF + rerank）命中制度条款
    │
    ▼
规则引擎（10 条确定性规则：金额匹配、抬头税号、重复报销、拆单、超额、报销时效、票据完整性…）

> 金额口径统一为**价税合计（含税总额）**：发票同时出现「金额 / 税额 / 价税合计」时，抽取与规则一律取价税合计；申请金额、流水核对、额度判断与入账均按此口径比较。
    │
    ├── 全过 + 低风险 ──→ 固定工作流直接给出结论
    │
    └── 异常路径 ──→ Decision Agent（工具调用循环，上限 8 步）
                        │ 可选工具：extract_document / search_policy /
                        │ match_bank_transaction / check_duplicate /
                        │ get_erp_record / request_human / preview_expense
                        │ ⚠️ 提交 ERP 的写操作不开放给 Agent
                        │ 只能由审批通过后的 Action Gateway 执行
                        ▼
                    Verifier 两层校验
                    第一层：确定性（证据存在性 / 制度引用 / 规则覆盖）
                    第二层：模型（结论-证据一致性 / 遗漏反证 / 自相矛盾）
                        │
                        ▼
                    人工多级审批（WAITING_APPROVAL：主管 → 财务 → 副总 → 总经理）
                        │
                        ▼
                    Action Gateway（幂等键 + 先 preview 再 submit + 提交后查询校验）
                        │
                        ▼
                    Mock ERP（6 种故障注入，进程内 ASGI 调用）
```

## 技术栈

| 层 | 技术 |
|---|---|
| 后端 | FastAPI · SQLAlchemy 2.0 async · Alembic · Pydantic Settings |
| 前端 | React 18 · TypeScript · Vite |
| 模型 | ModelGateway 抽象：Stub（确定性启发式）/ Remote（OpenAI 兼容） |
| 检索 | BM25 + bge-m3 向量（pgvector HNSW 索引）+ RRF 融合 + rerank |
| 鉴权 | 账号登录（PBKDF2 口令哈希）+ HMAC-SHA256 Token + RBAC 权限矩阵 |
| 观测 | Prometheus /metrics（可选 Bearer）+ 结构化 JSON 日志 + 请求 ID |
| 可靠性 | 固定窗口限流 + 案件级互斥锁（Redis/内存降级） + liveness/readiness 探针 |
| 安全 | 生产配置自检 + 安全响应头 + 上传魔数校验 + 请求体上限 |
| 部署 | 多阶段非 root 镜像 + nginx + docker-compose.prod + 备份恢复 + smoke_test |
| CI | ruff + pytest（含覆盖率）+ pip-audit + 前端 build + 镜像构建 |

## 工程结构

```
packages/
  core/          数据模型 · 状态机 · 迁移 · 鉴权与口令 · 指标 · 配置
                 日志 · 限流 · 案件锁 · Redis 客户端 · 健康检查
  gateway/       ModelGateway 抽象 + Stub + Remote
  documents/     解析 · OCR · 字段抽取
  retrieval/     制度切分 · BM25+向量混合检索（pgvector） · RRF · rerank
  rules/         10 条确定性规则 + 可解释风险评分
  approval/      审批矩阵路由（主管 → 财务 → 副总 → 总经理）与时效升级
  tools/         8 个工具 + 权限/超时/重试/Schema 校验
  erp/           Action Gateway（幂等/补偿） + Mock ERP 客户端
  agent/         Decision Agent 运行时
  verifier/      确定性 + 模型 两层验证
  orchestrator/  案件编排器（4 种实验模式）
  evals/         评测执行器 + 指标 + dataset_hash + bootstrap CI95
apps/
  api/           FastAPI 服务（案件/审批/成员管理/Trace/评测）
  web/           React 前端（登录 · 案件 · 审核 · 成员管理 · 评测）
  mock_erp/      Mock ERP（6 种故障注入）
infra/           Dockerfile · nginx · compose · Alembic · 种子生成
                本地模型服务 · ops 脚本
models/          模型权重目录（权重不入库，说明见 models/README.md）
tests/           163 项 · 内存 SQLite · 0 外部依赖 · 含生产基线用例
```

## 数据库与存储

默认使用 PostgreSQL（`pgvector/pg16` 镜像，本机 5433 端口），制度向量走 pgvector HNSW 索引；上传原件存本地 `data/_storage`，制度原文存 `data/policies`。模型权重不落地本机，见 [models/README.md](models/README.md)。

| 项 | 值 |
|---|---|
| 数据库 | `auditflow_local` |
| 连接串 | `postgresql+asyncpg://auditflow:auditflow@127.0.0.1:5433/auditflow_local` |
| 客户端连接 | Host `127.0.0.1` · Port `5433` · Database `auditflow_local` · User/Password `auditflow` |
| 启动数据库 | `docker compose -f infra/docker-compose.yml up -d postgres` |

演示账号（密码统一 `demo1234`）：

| 账号 | 角色 | 部门 |
|---|---|---|
| `u_1002` / `u_1007` | 员工 | 研发部 / 市场部 |
| `u_2001` / `u_2003` | 部门主管 | 研发部 / 市场部 |
| `reviewer_demo` | 财务 | 财务部 |
| `exec_demo` | 分管副总 | 管理部 |
| `chairman_demo` | 总经理 | 管理部 |
| `admin_demo` | 管理员 | 管理部 |

## 快速开始

### Windows 本地工作台

安装 Python 3.12+ 和 Node.js 22+ 后，在 `auditflow` 目录打开 PowerShell。`local.ps1` 会创建隔离运行时、执行迁移并生成制度与合成材料，不影响 `.env` 指向的正式库。

```powershell
./infra/local.ps1 -Action Prepare -Install
./infra/local.ps1 -Action Api   # 单独终端
./infra/local.ps1 -Action Web   # 单独终端
./infra/local.ps1 -Action Smoke # API 启动后运行，验证上传、送审、人工批准和模拟入账
```

打开 http://127.0.0.1:5173 ，用种子账号登录：员工 `u_1002`、部门主管 `u_2001`、财务 `reviewer_demo`、分管副总 `exec_demo`、总经理 `chairman_demo`、管理员 `admin_demo`，初始密码均为 `demo1234`。

合成材料位于 `data/fixtures`。上传图片或扫描 PDF 时需要启用远程模型（见下节）；纯文本凭证可直接用 Stub 跑通。

### 模型接入

系统把推理统一抽象为 OpenAI 兼容接口，三种部署形态都可用，权重与选择说明见 [models/README.md](models/README.md)。

| 形态 | 适用场景 | 配置 |
|---|---|---|
| 本机 GPU | 开发机或内网服务器有显卡 | 权重放 `models/`，运行 `python -m infra.model_server`，`MODEL_BASE_URL=http://127.0.0.1:8001/v1` |
| 远程 GPU（当前） | 本机无显卡，模型跑在 AutoDL 等实例 | 远端启动同一份 `infra/model_server.py`，本机 SSH 端口转发，`MODEL_BASE_URL` 指向本地隧道地址 |
| 无 GPU / 离线 | 流程联调、自动化测试 | `MODEL_PROVIDER=stub`，不产生真实推理 |

使用的模型：Qwen2.5-3B-Instruct（决策与抽取）、Qwen2.5-VL-3B-Instruct（单据图像识别）、bge-m3（1024 维向量）、bge-reranker-base（重排）。四个模型同卡加载约需 16 GB 显存。

远程接入时，先建立 SSH 本地端口转发，把远端模型服务保持在私网：

```powershell
./infra/local.ps1 -Action ModelCheck -Model Remote
./infra/local.ps1 -Action Prepare -Model Remote
./infra/local.ps1 -Action Api -Model Remote
./infra/local.ps1 -Action Smoke -Model Remote
```

## 主要接口

| 方法与路径 | 说明 |
|---|---|
| `POST /auth/login` · `GET /auth/me` | 账号登录、读取当前用户与部门/主管 |
| `POST /cases` · `POST /cases/{id}/documents` | 创建报销单、上传材料 |
| `POST /cases/{id}/run` | 触发抽取、检索、规则与模型审核 |
| `GET /cases/{id}` · `GET /cases/{id}/trace` | 案件详情（含审批链）、Trace 事件 |
| `GET /approvals/pending` · `POST /cases/{id}/approvals` | 待办列表、审批动作 |
| `GET /cases/{id}/approval-steps` | 多级审批链与每一级处理结果 |
| `GET/PATCH /admin/users` · `GET/POST/PATCH /admin/departments` | 成员角色、部门与主管配置（仅管理员） |
| `GET /system/model` · `GET /metrics` · `GET /health/ready` | 模型健康、指标、就绪探针 |

完整契约见开发环境的 `/docs`。

## ERP 和宿主系统

独立运行时，AuditFlow 提供自己的报销台账、凭证上传和审批页面。作为子系统时，宿主可使用 Bearer Token 调用现有 REST 接口，创建报销单、上传材料、提交审核、读取结论及执行授权审批。可在开发环境通过 `/docs` 查看请求和响应契约。

出站 ERP 对接可实现 `packages.erp.ErpAdapter` 并注入 `ActionGateway`，也可部署 HTTP 适配服务，在 `.env.prod` 中提供 `ERP_BASE_URL` 和可选的 `ERP_API_TOKEN`。适配服务负责 ERP 厂商的字段、单据类型、鉴权和状态映射。

当前入账校验按单张发票报销设计，申请金额必须与可识别的发票金额一致（统一按价税合计口径）。部分报销和多票合并需要单独定义金额分摊、证据匹配与查重规则。

| HTTP 方法和路径 | 适配服务须提供的行为 |
|---|---|
| `POST /expenses` | 根据 `Idempotency-Key` 创建或返回同一张单据，返回 `erp_id` 和状态。 |
| `POST /expenses/{erp_id}/submit` | 提交同一张单据，重复请求须安全。 |
| `GET /expenses/{erp_id}` | 返回权威状态及 `case_id`、`employee_id`、`vendor`、`amount`。 |
| `GET /expenses/{erp_id}/history` | 返回单据操作记录。 |
| `GET /health` | 返回适配服务及其依赖的就绪状态。 |

## 手动启动

```powershell
# 后端
conda create -n auditflow python=3.12 -y
conda activate auditflow
cd auditflow
pip install -e ".[dev]"

# 数据库/存储/模型等配置见 .env（默认 PostgreSQL：127.0.0.1:5433/auditflow_local）
# 先确保 Docker Desktop 已运行，并启动数据库：
# docker compose -f infra/docker-compose.yml up -d postgres
python -m alembic upgrade head
python -m infra.seed.run all
python -m uvicorn apps.api.main:app --host 127.0.0.1 --port 8000

# 前端（另开终端）
cd apps/web
npm ci
npm run dev
```

打开 http://localhost:5173 ，后端 API 文档 http://127.0.0.1:8000/docs 。

## 评测

```powershell
# 四组对照实验
python -m packages.evals.runner --compare

# 噪声压力（验证 Verifier 拦截能力）
$env:STUB_NOISE_RATE="0.2"
python -m packages.evals.runner --mode single_agent --out data/report_b.json
python -m packages.evals.runner --mode single_agent_verifier --out data/report_c.json
```

数据集 120 条（80 正常 / 38 异常 / 2 对抗），报告带 `dataset_hash` 指纹可复现。

## 测试

```powershell
pytest -q       # 163 passed，不需要 Docker / PostgreSQL / GPU
```

测试默认走 stub 模型与内存 SQLite，覆盖状态机、四组评测、API 端到端、账号登录与多级审批、
Action Gateway、Mock ERP、规则、检索（含 pgvector 退化路径）、权限，以及生产基线
（配置自检 / 探针 / 限流 / 上传校验 / 案件锁 / 指标鉴权）。

## 生产部署

生产形态由 `infra/docker-compose.prod.yml` 编排：PostgreSQL、Redis、MinIO 只在内部
`backend` 网络可达，仅 nginx 通过 `edge` 网络发布 `WEB_PORT`；API 容器以非 root 运行、
只读根文件系统，启动前自动执行 `alembic upgrade head`。

```powershell
# 1. 准备生产变量（切勿提交）
Copy-Item .env.prod.example .env.prod
# 按注释填写 POSTGRES_PASSWORD / MINIO_SECRET_KEY / AUTH_SECRET / CORS_ORIGINS
# 生成密钥：openssl rand -hex 24（数据库/对象存储）、openssl rand -hex 32（AUTH_SECRET）

# 2. 启动（Makefile 已带 --env-file）
make prod-up            # 等价于 docker compose --env-file .env.prod -f infra/docker-compose.prod.yml up -d --build
make prod-ps            # 查看容器与健康状态
make prod-logs          # 跟踪日志
make prod-smoke         # 冒烟：liveness/readiness/安全头/指标/系统信息
make prod-down
```

单副本部署可使用 `RATE_LIMIT_BACKEND=memory` / `CASE_LOCK_BACKEND=memory`；**多副本必须
改为 `redis`**，否则限流与案件串行只在单进程内生效。

### 健康探针

| 路径 | 用途 | 说明 |
|---|---|---|
| `/health` | 兼容旧探针 | 固定返回 `{status: ok, version}` |
| `/health/live` | liveness | 仅进程存活，不触达依赖 |
| `/health/ready` | readiness | 并行检查 database/storage/redis/erp；数据库不可用返回 503，其余降级为 `degraded` 但仍 200 |

`/health/ready` 同时返回 `production_warnings()`，例如 stub 模型、local 存储、默认密钥。

### 安全基线

`ENVIRONMENT=production` 时启动前会做硬性自检，任一条不满足直接拒绝启动：

- `AUTH_MODE` 必须为 `token`（`dev` 会信任可伪造的 `X-Role`）；
- `AUTH_SECRET` 不得为默认值且长度 ≥ 32；
- `CORS_ORIGINS` 不得为 `*`。

运行时另有：固定窗口限流（读 120/min、写 30/min，返回 429 与 `Retry-After`）、
请求体上限 413、扩展名白名单 + 文件头魔数校验、`X-Content-Type-Options` /
`X-Frame-Options` / `Referrer-Policy` / `Permissions-Policy` 安全头、
`/metrics` 可选 Bearer 鉴权、nginx CSP 与 `server_tokens off`。

### 日志与指标

- `LOG_FORMAT=json` 输出结构化日志，字段含 `request_id/method/path/status/duration_ms`，
  可用 `request_id`（响应头 `X-Request-ID`）串起单次请求；
- `/metrics` 为 Prometheus 文本格式，生产可通过 `METRICS_TOKEN` 限制抓取；
- 容器日志按 10MB / 3 份轮转，`restart: unless-stopped`。

### 备份与恢复

```powershell
# 数据库（pg_dump -Fc + sha256，默认保留 14 天）
bash infra/ops/backup.sh
# 恢复（--clean --if-exists，FORCE=1 跳过确认）
bash infra/ops/restore.sh backups/postgres_20261102_030000.dump
```

MinIO 证据文件需按对象存储自身策略单独备份，脚本注释中已说明。

### 上线前检查清单

- [ ] `.env.prod` 四项必填值已替换，且未提交到版本库
- [ ] `make prod-up` 后 `make prod-ps` 全部 `healthy`
- [ ] `make prod-smoke` 全绿
- [ ] `GET /health/ready` 无 `production_warnings`
- [ ] 备份脚本已加入定时任务并验证过一次恢复

## 设计取舍

| 决策 | 原因 |
|---|---|
| **只在异常路径用 Agent** | 报销审核顺序明确，大部分步骤不需要自由规划；固定工作流不调模型，省钱且可预测 |
| **submit_expense 不在 Agent 工具集** | Agent 只能 *提出* 提交建议，真正写入由编排层在 Verifier 通过 + 人工批准后经 Action Gateway 执行 |
| **结论必须绑定 evidence_id** | 所有可审计结论引用证据来源（文档/制度 ID、页码、原文引用、bbox） |
| **Verifier 两层不修改结论** | 只能否决，不能改——审计场景要求决策链可追溯 |
| **评测用 STUB_NOISE_RATE 确定性噪声** | 模拟真实模型偶发乐观误判，让 Verifier 拦截率在 stub 环境下也能量化出来 |
| **多级审批在 WAITING_APPROVAL 内完成** | 非最后一级只推进审批步骤、不产生 ERP 副作用；最后一级才创建执行待办，保证金额阈值链与入账的原子性 |
| **保守结论不被模型层否决** | need_info / escalate / reject 不放行款项，确定性检查通过后直接放行，避免小参数量验证模型误杀转人工结论 |
| **向量存 PostgreSQL 而非独立向量库** | 制度规模在十万切片以内，pgvector + HNSW 足够，且与元数据、审批、审计同库，备份与事务更简单 |
