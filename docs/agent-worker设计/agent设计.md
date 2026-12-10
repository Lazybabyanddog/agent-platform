# 企业级 Agent 运行管理中台设计方案 V1.0

## 1. 项目概述

### 1.1 项目背景

随着企业内部 AI 应用逐步落地，不同业务部门开始建设面向各自场景的 Agent，例如智能客服、知识问答、业务审核、风险识别、业务辅助决策等。

随着 Agent 数量增加，逐渐出现以下问题：

- Agent 分散开发，缺乏统一的管理入口。
- Agent 配置缺少统一规范，模型、Prompt、知识库和工具等资源难以集中管理。
- Agent 缺少统一的发布和版本管理机制。
- 不同业务系统接入 Agent 的方式不统一。
- Agent 执行过程缺乏统一的任务管理、状态追踪和运行监控。
- Agent 运行环境与业务逻辑耦合，难以统一扩缩容和维护。

因此，需要建设一个企业级 Agent 运行管理中台，为企业内部各业务系统提供统一的 Agent 注册、配置、发布、运行和监控能力。

### 1.2 项目定位

本项目定位为：

**企业级 Agent 运行管理中台，而不是完整的 Agent 可视化开发平台。**

平台重点解决 Agent 的生命周期管理和运行管理问题，不以可视化工作流设计器为核心。

平台主要职责：

1. 统一管理企业内部 Agent。
2. 提供配置式和代码式两种 Agent 构建模式。
3. 管理 Agent 配置、版本和发布。
4. 提供统一的 Agent Runtime 运行环境。
5. 支持异步任务执行和 Worker 动态加载。
6. 提供统一的运行监控和执行追踪。
7. 为业务系统提供标准化的 Agent 调用接口。

Agent 的具体业务逻辑主要由开发人员通过 Python、LangChain 和 LangGraph 实现，平台负责统一管理和运行。

### 1.3 建设目标

| 目标 | 说明 |
|---|---|
| 统一管理 | 建立企业级 Agent 注册和管理中心 |
| 灵活构建 | 同时支持配置式 Agent 和代码式 Agent |
| 版本管理 | 支持草稿、发布、版本快照和回滚 |
| 统一运行 | 建立统一 Runtime 和 Worker 执行体系 |
| 异步执行 | 支持长任务和异步 Agent Run |
| 运行监控 | 支持 Agent、Run、Graph Node 多层级监控 |
| 系统集成 | 提供统一 API，支持企业业务系统接入 |

---

## 2. 总体技术方案

### 2.1 技术选型

| 层次 | 技术选型 | 主要用途 |
|---|---|---|
| 管理后台 | Vue 3 + Element Plus | 管理端 UI |
| 管理服务 | Python + FastAPI | 管理 API、配置管理、发布管理 |
| Agent 框架 | LangChain | 模型、工具及检索集成 |
| 工作流引擎 | LangGraph | Agent 执行流程编排 |
| 运行服务 | Python + FastAPI | Runtime API |
| 任务队列 | RabbitMQ | 异步任务分发 |
| 关系数据库 | PostgreSQL | Agent、Release、Run 等业务数据 |
| 缓存 | Redis | Agent 配置缓存、运行辅助状态 |
| 状态持久化 | LangGraph Checkpointer | Graph 执行状态持久化 |
| 向量数据库 | Milvus（可选） | Agent 关联知识库的向量检索 |
| 监控追踪 | OpenTelemetry + 日志平台 | 运行指标和执行链路追踪 |

说明：

管理服务与 Runtime 可以在工程上模块化部署，也可以在初期采用同一套应用服务进行部署。二者在职责上需要区分。

### 2.2 部署模式

| 维度 | 已确定方案 |
|---|---|
| 多租户模式 | Multi Tenant |
| Runtime 部署 | Shared Runtime |
| 工程部署 | Modular |
| Agent 执行方式 | 动态加载 + 异步执行 |
| Worker 模式 | 多进程 Worker Pool |
| Agent 开发模式 | 配置式 + 代码式 |

平台采用共享 Runtime，不为每个 Agent 单独部署一套常驻运行服务。

Worker 根据任务中的 Agent 标识和 Release 版本，按需加载对应 Agent。

---

## 3. 平台功能列表

### 3.1 功能模块总览

| 一级模块 | 二级功能 | 功能说明 | 优先级 |
|---|---|---|---|
| 工作台 | 运行概览 | 展示 Agent 数量、运行次数、成功率等 | P1 |
| Agent 管理 | Agent 列表 | Agent 查询、筛选、创建、编辑、停用 | P0 |
| Agent 管理 | Agent 详情 | 查看基本信息、配置和版本 | P0 |
| Agent 管理 | Agent 注册 | 注册配置式或代码式 Agent | P0 |
| Agent 配置 | 模型配置 | 模型选择、参数配置 | P0 |
| Agent 配置 | Prompt 配置 | System Prompt、模板参数 | P0 |
| Agent 配置 | 知识库绑定 | 绑定可用知识库 | P1 |
| Agent 配置 | 工具绑定 | 绑定平台已注册工具 | P1 |
| Agent 配置 | 运行参数 | 超时、最大迭代次数等 | P1 |
| 版本发布 | 草稿管理 | 保存和修改 Agent 草稿配置 | P0 |
| 版本发布 | 发布管理 | 发布新版本，生成配置快照 | P0 |
| 版本发布 | 版本列表 | 查看历史 Release | P0 |
| 版本发布 | 版本回滚 | 将生产发布渠道切换到历史版本 | P1 |
| Runtime 管理 | Runtime 概览 | 查看 Runtime 运行状态 | P1 |
| Runtime 管理 | Worker 管理 | Worker 状态、负载、心跳 | P0 |
| Runtime 管理 | 执行环境 | 管理代码执行入口和运行环境 | P1 |
| 任务管理 | Run 列表 | 查看 Agent 执行任务 | P0 |
| 任务管理 | Run 详情 | 查看输入、输出、状态、耗时 | P0 |
| 任务管理 | 执行追踪 | 查看 Graph Node 执行链路 | P1 |
| 任务管理 | 任务取消 | 取消运行中的任务 | P1 |
| 监控中心 | Agent 监控 | Agent 调用量、成功率、耗时 | P1 |
| 监控中心 | Worker 监控 | CPU、内存、并发数、心跳 | P1 |
| 监控中心 | 异常监控 | 失败任务和异常信息 | P1 |
| 系统管理 | 租户管理 | 租户及租户资源隔离 | P1 |
| 系统管理 | 权限管理 | 用户、角色、资源权限 | P1 |
| 系统管理 | 操作审计 | 配置变更和发布记录 | P1 |

优先级说明：

- P0：第一阶段必须具备的核心能力。
- P1：第一阶段基础能力完成后逐步实现。
- P2：后续扩展能力。

### 3.2 平台功能边界

当前版本不把以下能力作为核心建设内容：

- 完整的可视化 Agent 工作流设计器。
- 面向非开发人员的通用代码生成平台。
- 每个 Agent 独立部署常驻进程。
- 复杂的通用分布式资源调度系统。
- 全功能 MCP Server 编排平台。

这些能力可以根据实际业务需要逐步扩展，不作为当前版本的前置条件。

---

## 4. 核心业务需求说明

### 4.1 Agent 管理

#### 4.1.1 Agent 类型

平台支持两种 Agent 类型。

**配置式 Agent**

由平台提供通用执行引擎，开发人员或管理员通过平台配置 Agent 的执行参数。

典型配置：

- 模型。
- System Prompt。
- 知识库。
- Tools。
- 执行参数。

执行逻辑由平台内置的通用引擎负责。

**代码式 Agent**

由开发人员通过 Python 和 LangGraph 实现 Agent 的具体执行逻辑，再注册到平台。

开发者需要提供：

- Agent 唯一标识。
- Agent 名称及描述。
- 执行入口。
- Graph 构建逻辑。
- 支持的配置参数定义。
- 输入和输出 Schema。

平台负责管理其配置和运行。

代码式 Agent 同样支持模型、Prompt、知识库、工具等配置，但只能使用代码入口明确支持的配置能力。

例如，开发人员定义了模型和工具可注入，那么业务人员可以在平台上修改模型和工具绑定，而不需要修改 Python 代码。

需要注意：工具替换需要满足执行逻辑所要求的输入输出 Schema，不能假定所有工具都可以任意替换。

#### 4.1.2 Agent 基本信息

每个 Agent 包含：

| 字段 | 说明 |
|---|---|
| agent_id | Agent 唯一标识 |
| agent_name | Agent 名称 |
| description | Agent 描述 |
| agent_type | CONFIG / CODE |
| tenant_id | 所属租户 |
| status | 启用、停用 |
| owner | 负责人 |
| created_at | 创建时间 |
| updated_at | 更新时间 |

Agent 的身份信息与其配置版本分离。

#### 4.1.3 Agent 生命周期

Agent 的基本生命周期：

创建 → 配置 → 保存草稿 → 发布 → 生产运行 → 版本更新或回滚。

### 4.2 Agent 配置管理

Agent 配置采用统一配置模型。

建议配置内容：

```json
{
  "model": {
    "provider": "model_provider",
    "model_name": "model_name",
    "temperature": 0.2,
    "max_tokens": 4096
  },
  "prompt": {
    "system_prompt": "你是一个企业智能助手"
  },
  "knowledge": {
    "knowledge_base_ids": []
  },
  "tools": {
    "tool_ids": []
  },
  "runtime": {
    "timeout": 300,
    "max_iterations": 10
  }
}
```

上述配置仅为结构示例，具体 Schema 根据不同 Agent 类型进行扩展。

配置管理需要满足：

1. 支持配置草稿保存。
2. 修改配置不直接影响生产运行。
3. 配置发布后生成不可变版本快照。
4. 运行中的任务绑定固定 Release。
5. 不同 Release 可以并存。
6. 支持历史版本查询和回滚。

### 4.3 Agent 版本发布

#### 4.3.1 核心概念

| 概念 | 说明 |
|---|---|
| Agent Definition | Agent 身份和基本定义 |
| Draft | 当前可编辑草稿 |
| Release | 已发布的不可变版本 |
| Runtime | Agent 运行环境 |
| Run | 一次具体的 Agent 执行任务 |

#### 4.3.2 发布规则

发布时：

1. 校验 Agent 配置完整性。
2. 校验模型、工具和知识库引用。
3. 校验代码式 Agent 的执行入口及配置 Schema。
4. 生成完整配置快照。
5. 创建新的 Release。
6. 更新生产发布渠道指向新版本。

例如：

```text
Agent-A
  ├── Release-v1
  ├── Release-v2
  └── Release-v3  ← 当前生产版本
```

#### 4.3.3 版本隔离

每次 Run 创建时，固定对应的 release_id。

例如：

```text
Run-001 → Agent-A / Release-v1
Run-002 → Agent-A / Release-v2
Run-003 → Agent-A / Release-v3
```

即使生产版本已经从 v2 更新到 v3，之前使用 v2 的运行任务也不会自动切换到 v3。

回滚通过修改生产发布渠道指向历史 Release 实现，不覆盖原版本。

#### 4.3.4 配置发布与代码发布的区别

普通配置变化，例如修改 Prompt、模型或工具绑定，不需要重新部署 Python Runtime 服务。

代码执行逻辑发生变化时，需要发布新的代码包、镜像或执行环境版本。

因此，配置版本和代码制品版本需要能够关联，但不应混为一个概念。

### 4.4 Agent Runtime 运行管理

#### 4.4.1 Runtime 定义

Runtime 是负责接收、加载和执行 Agent 的运行时系统。

Runtime 不等于一个操作系统线程，也不要求每个 Agent 对应一个独立进程。

本平台采用：

**统一 Runtime API + 多进程 Worker 执行模型。**

#### 4.4.2 Runtime 主要职责

- 接收业务系统的 Agent 调用。
- 解析 Agent 标识和发布版本。
- 创建 Run 记录。
- 投递异步任务。
- 管理任务状态。
- 查询执行结果。
- 提供任务取消等运行管理接口。

#### 4.4.3 Worker 主要职责

Worker 是实际执行 Agent Graph 的工作进程。

主要职责：

- 从 MQ 获取待执行任务。
- 根据 agent_id、release_id 加载对应 Agent。
- 构建或复用 Graph。
- 执行 Agent Run。
- 更新 Run 执行状态。
- 持久化 Graph Checkpoint。
- 上报执行日志和监控信息。

#### 4.4.4 动态加载机制

Worker 不需要在启动时加载全部 Agent。

采用按需加载：

1. Worker 接收到 Run 任务。
2. 根据 tenant_id、agent_id、release_id 查询本地缓存。
3. 缓存命中时复用已构建的 Graph。
4. 缓存未命中时加载 Release 配置快照。
5. 获取对应代码执行入口。
6. 注入模型、Prompt、Tools、Knowledge 等配置。
7. 构建 Graph 并放入本地缓存。
8. 执行本次 Run。

缓存 Key：

```text
tenant_id:agent_id:release_id
```

缓存内容可以包括：

- Release 配置。
- 编译后的 Graph。
- Prompt 模板。
- 模型客户端。
- 满足复用条件的 Tool 实例。

不应共享缓存：

- Run State。
- 用户上下文。
- 对话历史。
- 单次执行产生的中间状态。

Graph 可以复用，但每次 Run 的执行状态必须隔离。

#### 4.4.5 Worker 部署策略

建议采用多个 Worker 进程组成 Worker Pool。

初期采用共享 Worker Pool。

后续如果出现不同 Python 依赖版本、特殊资源需求或不可信代码隔离需求，再按执行环境划分 Worker Pool 或独立容器。

不采用每个 Agent 一个常驻进程的默认模式。

### 4.5 异步任务管理

#### 4.5.1 任务执行流程

业务系统调用 Runtime API 后：

1. Runtime 校验 Agent 和发布版本。
2. 创建 Run 记录。
3. 持久化任务信息。
4. 将任务投递到 RabbitMQ。
5. Worker 竞争消费消息。
6. Worker 加载 Agent Release。
7. 执行 Graph。
8. 更新 Run 状态和执行结果。
9. 业务系统通过查询接口或事件推送获取执行进度。

#### 4.5.2 任务状态

建议初始状态：

| 状态 | 说明 |
|---|---|
| PENDING | 任务已创建 |
| QUEUED | 已进入待执行队列 |
| RUNNING | 正在执行 |
| WAITING | 等待人工输入或外部条件 |
| SUCCEEDED | 执行成功 |
| FAILED | 执行失败 |
| CANCELLED | 已取消 |

具体状态流转规则在任务模块详细设计阶段确定。

#### 4.5.3 可靠性要求

- Run 信息必须先持久化。
- 数据库写入和 MQ 投递需要考虑一致性，建议采用 Transactional Outbox。
- Worker 使用消息确认机制。
- Worker 通过 Lease 机制标识任务执行所有权。
- Worker 异常退出后，支持识别过期任务并恢复或重试。
- 使用 attempt_no 或 fencing token 避免旧 Worker 恢复后继续写入任务结果。
- 对外部副作用操作采用幂等设计。

平台采用至少一次任务投递和执行语义，不承诺外部业务操作 exactly-once。

LangGraph Checkpointer 负责工作流状态持久化和恢复，但不能替代业务任务表，也不能自动保证外部工具调用只执行一次。

### 4.6 运行监控

监控分为三个层级。

#### 4.6.1 Worker 监控

| 指标 | 说明 |
|---|---|
| Worker 状态 | 在线、离线、异常 |
| CPU | Worker CPU 使用率 |
| Memory | Worker 内存使用率 |
| Heartbeat | 心跳时间 |
| Running Count | 当前执行任务数 |
| Max Concurrency | 最大并发能力 |

#### 4.6.2 Agent Run 监控

| 指标 | 说明 |
|---|---|
| Run ID | 执行任务标识 |
| Agent | 所属 Agent |
| Release | 使用版本 |
| Status | 执行状态 |
| Start Time | 开始时间 |
| Duration | 执行耗时 |
| Token Usage | Token 消耗 |
| Model Calls | 模型调用次数 |
| Error | 异常信息 |

#### 4.6.3 Graph Node 监控

记录：

- Node 名称。
- 开始时间。
- 结束时间。
- 执行耗时。
- 执行结果。
- 异常信息。
- 重试次数。
- 输入输出摘要。

涉及敏感数据时，需要对输入输出进行脱敏，不能默认记录全部原始内容。

建议结合 OpenTelemetry 建立统一的执行链路追踪。

---

## 5. 总体系统架构设计

### 5.1 架构分层

平台分为五个主要层次：

1. 接入层。
2. 管理层。
3. Runtime 运行层。
4. 基础设施层。
5. 监控层。

### 5.2 总体架构图

```mermaid
flowchart TB
    subgraph Client["接入层"]
        UI["Agent 管理后台"]
        BIZ["企业业务系统<br/>Spring Cloud"]
    end

    subgraph Manage["管理层"]
        AM["Agent 管理"]
        CM["配置管理"]
        RM["版本发布管理"]
        TM["工具与知识库绑定"]
        SYS["租户与权限管理"]
    end

    subgraph Runtime["Runtime 运行层"]
        API["Runtime API"]
        DISPATCH["任务投递"]
        MQ["RabbitMQ"]
        subgraph Pool["Worker Pool"]
            W1["Worker 01"]
            W2["Worker 02"]
            W3["Worker N"]
        end
        LOADER["Agent 动态加载器"]
        GRAPH["LangGraph 执行引擎"]
    end

    subgraph Infra["基础设施层"]
        PG["PostgreSQL"]
        REDIS["Redis"]
        CP["LangGraph Checkpointer"]
        MODEL["模型服务"]
        TOOLS["Tool / MCP 服务"]
        KB["知识库 / Milvus"]
    end

    subgraph Monitor["监控层"]
        TRACE["执行链路追踪"]
        LOG["日志中心"]
        METRIC["指标监控"]
    end

    UI --> Manage
    BIZ --> API
    Manage --> PG
    API --> PG
    API --> DISPATCH
    DISPATCH --> MQ
    MQ --> W1
    MQ --> W2
    MQ --> W3
    W1 --> LOADER
    W2 --> LOADER
    W3 --> LOADER
    LOADER --> GRAPH
    GRAPH --> MODEL
    GRAPH --> TOOLS
    GRAPH --> KB
    GRAPH --> CP
    W1 --> REDIS
    W2 --> REDIS
    W3 --> REDIS
    API --> REDIS
    GRAPH --> TRACE
    W1 --> LOG
    W2 --> LOG
    W3 --> LOG
    TRACE --> METRIC
```

### 5.3 核心组件职责

| 组件 | 核心职责 |
|---|---|
| Agent 管理中心 | Agent 注册、查询、编辑 |
| 配置管理中心 | 模型、Prompt、知识库、工具配置 |
| 发布管理中心 | Release 创建、版本管理、回滚 |
| Runtime API | 接收请求、创建 Run、查询状态 |
| RabbitMQ | 异步任务分发 |
| Worker Pool | 执行 Agent Run |
| Agent Loader | 动态加载 Agent 和构建 Graph |
| LangGraph | Agent 工作流执行 |
| PostgreSQL | 业务数据和任务数据持久化 |
| Redis | 配置缓存和运行辅助状态 |
| Checkpointer | Graph 状态持久化 |
| 监控系统 | Worker、Run、Node 级监控 |

### 5.4 部署架构图

```mermaid
flowchart TB
    LB["负载均衡"]

    subgraph App["应用服务集群"]
        UI["管理后台"]
        M1["Management API"]
        M2["Runtime API"]
    end

    subgraph Queue["任务消息层"]
        MQ["RabbitMQ Cluster"]
    end

    subgraph Workers["Agent 执行集群"]
        W1["Worker Process 01"]
        W2["Worker Process 02"]
        W3["Worker Process N"]
    end

    subgraph Data["数据层"]
        PG["PostgreSQL"]
        REDIS["Redis"]
        CP["Checkpoint Store"]
    end

    subgraph External["外部 AI 服务"]
        LLM["LLM 服务"]
        TOOL["工具服务"]
        KB["知识库服务"]
    end

    LB --> UI
    LB --> M1
    LB --> M2
    M1 --> PG
    M2 --> PG
    M2 --> MQ
    MQ --> W1
    MQ --> W2
    MQ --> W3
    W1 --> REDIS
    W2 --> REDIS
    W3 --> REDIS
    W1 --> CP
    W2 --> CP
    W3 --> CP
    W1 --> LLM
    W2 --> TOOL
    W3 --> KB
```

说明：

- Management API 和 Runtime API 在逻辑上分离。
- Worker 可以独立扩缩容。
- Worker 不需要为每个 Agent 单独部署。
- PostgreSQL 保存平台业务数据。
- Checkpointer 保存 Graph 执行状态。
- Redis 用于缓存及运行辅助能力。

---

## 6. 核心业务流程设计

### 6.1 Agent 创建与发布流程

```mermaid
flowchart TD
    A["创建 Agent"] --> B{"选择 Agent 类型"}
    B --> C["配置式 Agent"]
    B --> D["代码式 Agent"]
    C --> E["配置模型、Prompt、Tools、Knowledge"]
    D --> F["注册代码入口和配置 Schema"]
    E --> G["保存 Draft"]
    F --> G
    G --> H["发布校验"]
    H --> I{"校验是否通过"}
    I -->|否| J["返回错误信息"]
    I -->|是| K["生成 Release 快照"]
    K --> L["更新生产发布渠道"]
```

### 6.2 Agent Run 执行流程

```mermaid
sequenceDiagram
    participant B as Business System
    participant API as Runtime API
    participant DB as PostgreSQL
    participant MQ as RabbitMQ
    participant W as Worker
    participant L as Agent Loader
    participant G as LangGraph

    B->>API: 调用 Agent
    API->>DB: 创建 Run
    API->>MQ: 投递任务
    API-->>B: 返回 run_id

    MQ->>W: 分发任务
    W->>DB: 获取任务信息
    W->>L: 加载 Agent Release
    L-->>W: 返回 Graph
    W->>G: 执行 Graph
    G-->>W: 执行结果
    W->>DB: 更新 Run 状态
    W-->>MQ: ACK
```

### 6.3 Agent 动态加载流程

```mermaid
flowchart TD
    A["Worker 获取 Run"] --> B["解析 tenant_id / agent_id / release_id"]
    B --> C["查询本地 Graph 缓存"]
    C --> D{"缓存命中？"}
    D -->|是| E["复用 Graph"]
    D -->|否| F["加载 Release 配置快照"]
    F --> G["获取代码执行入口"]
    G --> H["注入运行配置"]
    H --> I["构建 LangGraph"]
    I --> J["写入本地缓存"]
    J --> E
    E --> K["创建独立 Run State"]
    K --> L["执行 Graph"]
```

---

## 7. 核心数据模型设计初稿

### 7.1 Agent 定义表：agent_definition

| 字段 | 类型 | 说明 |
|---|---|---|
| id | BIGINT | 主键 |
| tenant_id | VARCHAR | 租户 ID |
| agent_id | VARCHAR | Agent 唯一标识 |
| name | VARCHAR | Agent 名称 |
| description | TEXT | 描述 |
| agent_type | VARCHAR | CONFIG / CODE |
| status | VARCHAR | 状态 |
| owner | VARCHAR | 负责人 |
| created_at | TIMESTAMP | 创建时间 |
| updated_at | TIMESTAMP | 更新时间 |

### 7.2 Agent 草稿配置表：agent_draft

| 字段 | 类型 | 说明 |
|---|---|---|
| id | BIGINT | 主键 |
| agent_id | VARCHAR | Agent 标识 |
| tenant_id | VARCHAR | 租户 ID |
| config_json | JSONB | 配置内容 |
| code_artifact_version | VARCHAR | 代码制品版本 |
| updated_by | VARCHAR | 修改人 |
| updated_at | TIMESTAMP | 修改时间 |

### 7.3 Agent 发布版本表：agent_release

| 字段 | 类型 | 说明 |
|---|---|---|
| id | BIGINT | 主键 |
| release_id | VARCHAR | Release 唯一标识 |
| agent_id | VARCHAR | Agent 标识 |
| tenant_id | VARCHAR | 租户 ID |
| version | VARCHAR | 版本号 |
| config_snapshot | JSONB | 完整配置快照 |
| code_artifact_version | VARCHAR | 代码制品版本 |
| status | VARCHAR | 发布状态 |
| created_by | VARCHAR | 发布人 |
| created_at | TIMESTAMP | 发布时间 |

### 7.4 Agent 发布渠道表：agent_deployment

| 字段 | 类型 | 说明 |
|---|---|---|
| id | BIGINT | 主键 |
| tenant_id | VARCHAR | 租户 ID |
| agent_id | VARCHAR | Agent 标识 |
| environment | VARCHAR | 环境，例如 PROD |
| release_id | VARCHAR | 当前指向的 Release |
| updated_at | TIMESTAMP | 更新时间 |

### 7.5 Agent Run 表：agent_run

| 字段 | 类型 | 说明 |
|---|---|---|
| id | BIGINT | 主键 |
| run_id | VARCHAR | Run 唯一标识 |
| tenant_id | VARCHAR | 租户 ID |
| agent_id | VARCHAR | Agent 标识 |
| release_id | VARCHAR | 固定执行版本 |
| thread_id | VARCHAR | LangGraph Thread ID |
| worker_id | VARCHAR | 执行 Worker |
| status | VARCHAR | 任务状态 |
| input_data | JSONB | 输入数据 |
| output_data | JSONB | 输出数据 |
| error_message | TEXT | 异常信息 |
| attempt_no | INT | 执行尝试次数 |
| started_at | TIMESTAMP | 开始时间 |
| finished_at | TIMESTAMP | 完成时间 |
| created_at | TIMESTAMP | 创建时间 |

### 7.6 Worker 实例表：worker_instance

| 字段 | 类型 | 说明 |
|---|---|---|
| id | BIGINT | 主键 |
| worker_id | VARCHAR | Worker 唯一标识 |
| hostname | VARCHAR | 主机名 |
| status | VARCHAR | 状态 |
| max_concurrency | INT | 最大并发 |
| running_count | INT | 当前执行数 |
| cpu_usage | DECIMAL | CPU 使用率 |
| memory_usage | DECIMAL | 内存使用率 |
| last_heartbeat | TIMESTAMP | 最后心跳时间 |
| created_at | TIMESTAMP | 创建时间 |

说明：

以上为核心表的概念设计。正式开发时还需要补充唯一索引、外键约束、租户隔离、状态字段约束、Outbox、Lease、执行事件和审计记录等表结构。

---

## 8. 管理后台原型 UI 设计

### 8.1 整体布局

采用企业后台常见的左侧导航 + 顶部导航 + 内容区布局。

```text
┌────────────────────────────────────────────────────────────┐
│  LOGO  Agent 管理中台                         用户 / 租户    │
├───────────────┬────────────────────────────────────────────┤
│               │                                            │
│  工作台       │                                            │
│               │                                            │
│  Agent 管理   │               页面内容区域                 │
│    Agent 列表 │                                            │
│    Agent 创建 │                                            │
│               │                                            │
│  版本发布     │                                            │
│               │                                            │
│  运行管理     │                                            │
│    Run 列表   │                                            │
│    Worker     │                                            │
│               │                                            │
│  监控中心     │                                            │
│               │                                            │
│  系统管理     │                                            │
│               │                                            │
└───────────────┴────────────────────────────────────────────┘
```

### 8.2 工作台首页

页面目标：快速掌握平台整体运行情况。

```text
┌────────────────────────────────────────────────────────────┐
│ 工作台                                                     │
├──────────────┬──────────────┬──────────────┬───────────────┤
│ Agent 总数   │ 今日运行次数 │ 成功率       │ 在线 Worker   │
│  128         │  2,580       │  98.6%       │  20 / 20      │
├──────────────┴──────────────┴──────────────┴───────────────┤
│                                                            │
│ Agent 调用趋势                    Run 执行状态              │
│                                                            │
│       [趋势图]                         [状态统计图]         │
│                                                            │
├────────────────────────────────────────────────────────────┤
│ 最近运行任务                                               │
│ Run ID     Agent      状态       耗时       创建时间       │
│ RUN-001    客服助手   成功       2.3s       10:20          │
│ RUN-002    理赔助手   运行中     --         10:21          │
│ RUN-003    风控助手   失败       5.2s       10:22          │
└────────────────────────────────────────────────────────────┘
```

### 8.3 Agent 列表页面

页面目标：统一管理已注册的 Agent。

```text
┌────────────────────────────────────────────────────────────┐
│ Agent 管理                                  [+ 创建 Agent]  │
├────────────────────────────────────────────────────────────┤
│ 名称 [____________] 类型 [全部 ▼] 状态 [全部 ▼] [查询]      │
├────────────────────────────────────────────────────────────┤
│ Agent 名称   类型    当前版本   状态    负责人    操作      │
│ 客服助手     配置式  v1.2       启用    张三      详情 编辑 │
│ 理赔助手     代码式  v2.0       启用    李四      详情 编辑 │
│ 风控助手     代码式  v1.0       停用    王五      详情 编辑 │
└────────────────────────────────────────────────────────────┘
```

Agent 详情页面包含：

- 基本信息。
- Agent 类型。
- 当前发布版本。
- 草稿配置。
- 历史版本。
- 最近运行记录。

### 8.4 Agent 创建与配置页面

创建流程：

```text
第一步：基本信息
    Agent 名称
    Agent 标识
    Agent 描述
    Agent 类型

第二步：执行配置
    模型配置
    Prompt 配置
    知识库绑定
    工具绑定
    运行参数

第三步：执行入口（代码式 Agent）
    代码制品
    执行入口
    配置 Schema
    输入 Schema
    输出 Schema

第四步：校验与保存
    配置校验
    保存草稿
```

配置页面示意：

```text
┌────────────────────────────────────────────────────────────┐
│ 创建 Agent                                                  │
├────────────────────────────────────────────────────────────┤
│ 基本信息 | 模型配置 | Prompt | 知识库 | Tools | 运行参数     │
├────────────────────────────────────────────────────────────┤
│                                                            │
│ 模型提供商       [OpenAI Compatible ▼]                     │
│ 模型名称         [模型名称____________]                     │
│ Temperature      [0.2________________]                      │
│ Max Tokens       [4096_______________]                      │
│                                                            │
│ System Prompt                                                │
│ ┌────────────────────────────────────────────────────────┐ │
│ │ 你是一个企业智能助手...                                 │ │
│ └────────────────────────────────────────────────────────┘ │
│                                                            │
│                                      [保存草稿] [下一步]    │
└────────────────────────────────────────────────────────────┘
```

代码式 Agent 应额外提供配置 Schema 展示，明确哪些字段允许业务人员修改。

### 8.5 版本发布页面

```text
┌────────────────────────────────────────────────────────────┐
│ Agent 发布管理：客服助手                                    │
├────────────────────────────────────────────────────────────┤
│ 当前生产版本：v1.2                                          │
│                                                            │
│ 草稿状态：有未发布变更                                      │
│                                                            │
│ [查看配置差异]                         [发布新版本]         │
├────────────────────────────────────────────────────────────┤
│ 历史版本                                                   │
│ 版本     发布时间       发布人     状态       操作          │
│ v1.2     12-07 10:00    张三       生产       查看          │
│ v1.1     12-05 14:00    李四       历史版本   查看 / 回滚   │
│ v1.0     12-01 09:00    张三       历史版本   查看 / 回滚   │
└────────────────────────────────────────────────────────────┘
```

发布操作需要展示配置差异、发布说明和版本信息。

### 8.6 Run 任务管理页面

```text
┌────────────────────────────────────────────────────────────┐
│ Run 任务管理                                                │
├────────────────────────────────────────────────────────────┤
│ Run ID [________] Agent [全部 ▼] 状态 [全部 ▼] [查询]       │
├────────────────────────────────────────────────────────────┤
│ Run ID   Agent     Release  状态       耗时      操作       │
│ RUN-001  客服助手  v1.2     成功       2.3s      详情       │
│ RUN-002  理赔助手  v2.0     运行中     --        详情       │
│ RUN-003  风控助手  v1.0     失败       5.2s      详情       │
└────────────────────────────────────────────────────────────┘
```

Run 详情页面：

```text
┌────────────────────────────────────────────────────────────┐
│ Run 详情：RUN-001                                           │
├────────────────────────────────────────────────────────────┤
│ Agent：客服助手                                             │
│ Release：v1.2                                               │
│ Worker：worker-03                                           │
│ 状态：成功                                                  │
│ 开始时间：10:20:00                                          │
│ 结束时间：10:20:02                                          │
│ 执行耗时：2.3s                                              │
├────────────────────────────────────────────────────────────┤
│ 执行链路                                                   │
│                                                            │
│ START                                                      │
│   │                                                        │
│   ▼                                                        │
│ 意图识别       120ms                                        │
│   │                                                        │
│   ▼                                                        │
│ 知识检索       350ms                                        │
│   │                                                        │
│   ▼                                                        │
│ LLM 生成       1800ms                                       │
│   │                                                        │
│   ▼                                                        │
│ END                                                        │
├────────────────────────────────────────────────────────────┤
│ 输入参数 | 输出结果 | 执行日志 | 异常信息                   │
└────────────────────────────────────────────────────────────┘
```

### 8.7 Worker 管理页面

```text
┌────────────────────────────────────────────────────────────┐
│ Worker 管理                                                 │
├────────────────────────────────────────────────────────────┤
│ Worker 总数：20    在线：19    异常：1                      │
├────────────────────────────────────────────────────────────┤
│ Worker ID   状态    CPU    内存    执行任务    最大并发     │
│ worker-01   在线    35%    52%     8           10           │
│ worker-02   在线    42%    61%     6           10           │
│ worker-03   在线    28%    45%     10          10           │
│ worker-04   离线    --     --      0           10           │
└────────────────────────────────────────────────────────────┘
```

Worker 详情可以查看：

- 基本运行状态。
- CPU、内存趋势。
- 当前执行任务。
- 心跳时间。
- 已加载 Agent Release。
- 错误和重启记录。

---

## 9. 非功能性需求

### 9.1 性能要求

- 管理 API 和 Runtime API 应支持水平扩展。
- Worker 数量应支持按任务量扩缩容。
- Agent Graph 应支持本地缓存复用。
- 任务队列应支持积压和异步消费。
- 不应因为单个 Agent 执行时间较长而阻塞整个 Runtime API。

具体 QPS、并发数、响应时间目标，需要结合实际业务规模进行压测后确定。

### 9.2 可靠性要求

- Run 数据持久化。
- MQ 投递具备可靠性保障。
- Worker 异常后能够识别失效任务。
- 任务重试需要有次数和策略限制。
- 外部工具调用需要考虑幂等。
- Graph Checkpoint 支持必要的执行恢复。

### 9.3 安全性要求

- 多租户数据隔离。
- Agent 访问权限控制。
- 模型密钥和工具凭证加密存储。
- 代码式 Agent 执行环境需要安全隔离。
- 日志和执行数据需要脱敏。
- Agent 发布、修改和回滚需要操作审计。

### 9.4 可观测性要求

- 统一 Run ID 和 Trace ID。
- 记录 Worker 执行信息。
- 记录 Graph Node 执行过程。
- 记录模型调用和工具调用耗时。
- 记录异常及重试信息。
- 支持根据 Run ID 查询完整执行链路。

---

## 10. 项目实施阶段建议

### 第一阶段：Agent 管理与版本管理

建设内容：

- Agent 注册。
- 配置式 Agent。
- 代码式 Agent 注册。
- 模型、Prompt、Tools、Knowledge 配置。
- Draft 管理。
- Release 发布。
- 版本查询和回滚。

阶段目标：完成 Agent 统一管理和发布。

### 第二阶段：Runtime 与 Worker 执行体系

建设内容：

- Runtime API。
- Run 任务管理。
- RabbitMQ 异步任务队列。
- Worker Pool。
- Agent 动态加载。
- Graph 缓存。
- LangGraph Checkpointer。
- Worker 心跳和 Lease。

阶段目标：实现 Agent 统一异步执行。

### 第三阶段：运行监控与管理

建设内容：

- Run 监控。
- Worker 监控。
- Graph Node 追踪。
- 日志查询。
- 异常管理。
- Token 消耗统计。
- 运行趋势分析。

阶段目标：实现 Agent 运行全过程可观测。

### 第四阶段：企业级扩展

建设内容：

- 完善多租户和权限体系。
- Tool 注册与发现体系。
- MCP 集成。
- 更完善的执行环境隔离。
- 多 Worker Pool。
- 更完善的任务调度策略。

阶段目标：形成可支撑企业多业务场景的 Agent 运行管理基础设施。

---

## 11. 当前方案待进一步确认的问题

以下问题尚未形成最终设计，不应在第一版中提前固化。

| 问题 | 当前状态 |
|---|---|
| 业务系统如何接入 Agent | 已确定统一 Runtime API，具体鉴权与协议待定 |
| Tool 注册中心 | 需要进一步设计 |
| MCP Server 部署模式 | 已倾向独立服务与混合注册模式，细节待定 |
| Agent 长期记忆 | 待设计 |
| LangGraph Thread 与 Run 关系 | 已明确概念区别，数据模型待细化 |
| SSE / WebSocket | 待确定 |
| Agent 取消机制 | 待细化 |
| 代码制品管理 | 待设计 |
| Python 依赖环境隔离 | 待设计 |
| 知识库版本快照 | 待确定 |
| 租户配额与资源调度 | 当前不作为第一阶段重点 |

---

## 12. 方案总结

本方案建设的是一个面向企业内部业务系统的 Agent 运行管理中台。

平台采用 Python + FastAPI + LangChain + LangGraph 技术体系，以配置式和代码式两种方式管理 Agent，通过 Draft 和 Release 机制实现配置版本管理。

运行层采用统一 Runtime API 和多进程 Worker Pool，通过 RabbitMQ 实现异步任务分发，Worker 根据任务中的 Agent 标识和发布版本动态加载对应 Graph。

数据层使用 PostgreSQL 管理 Agent、Release 和 Run 等业务数据，Redis 提供缓存及运行辅助能力，LangGraph Checkpointer 负责工作流状态持久化。

平台通过 Worker、Run 和 Graph Node 三个层次实现运行监控，逐步形成统一、可管理、可扩展、可观测的企业 Agent 运行基础设施。

**核心设计原则：Agent 业务逻辑由开发者实现，Agent 生命周期由平台管理，Agent 执行由统一 Runtime 承载。**