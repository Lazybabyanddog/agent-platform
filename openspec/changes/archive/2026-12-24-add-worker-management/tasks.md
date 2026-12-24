# Tasks

## 1. 访问控制与角色契约

- [ ] 1.1 新增 `require_platform_admin(actor)`（角色含 `platform_admin` 才放行，否则 403 `FORBIDDEN`），角色常量复用 `ROLE_PLATFORM_ADMIN`，不新造字符串。验证：单测断言租户管理员被拒、平台管理员放行、无角色被拒。
- [ ] 1.2 `LoginResponse` 增加 `roles`，与 `GET /me` 口径一致。验证：集成测试断言登录与 `/me` 返回的 `roles` 相同，且租户管理员不含 `platform_admin`。
- [ ] 1.3 测试夹具增加"平台管理员账号"构造器（注册后挂 `platform_admin` 角色，system session 写 membership/user_role）。验证：用该夹具能取到 200，用既有 `admin_headers`（租户管理员）取到 403——为后续用例提供两套身份。
- [ ] 1.4 前端会话契约：`session` store 增加 `roles` 与 `hasRole()`（持久化与 `restore()` 同步更新），`NavItem` 增加可选 `role` 过滤并在导航渲染中生效。验证：`vue-tsc` 通过；手动切换两种账号，侧栏差异符合 `console/navigation` 规格。

## 2. Worker 查询接口

- [ ] 2.1 新增 `GET /api/v1/workers`：返回 `instances`（worker_id、hostname、status、max_concurrency、running_count、cpu_usage、memory_usage、last_heartbeat）、`summary`（total/online/running/offline）与 `stale_after_s`（取 `2 × worker_heartbeat_interval_s`，与离线判定同源）。验证：集成测试插入一条在线、一条离线实例，断言汇总与明细一致、离线计入 `offline`、`running` 等于二者之和。
- [ ] 2.2 空池行为：无实例时返回空列表与全 0 汇总，不报错。验证：集成测试（清表后查询）。
- [ ] 2.3 `psutil` 进入后端依赖，runner 启动时预热一次 CPU 采样（丢弃首值）。验证：起 runner 等两个心跳周期后查库，`cpu_usage` 非空且非全 0；缺库路径保持 `null`。

## 3. Worker 管理页

- [ ] 3.1 新增 `WorkerView.vue` 与路由 `/workers`：顶部四张池级 KPI（实例总数、在线、执行中任务、离线）。验证：页面数字与 `GET /workers` 的 `summary` 完全一致。
- [ ] 3.2 实例卡片：主机名、实例标识、状态标签、执行中/最大并发、CPU 与内存进度、心跳距今；满负荷、离线、心跳过旧三种状态有差异化样式。验证：手工构造满载与离线数据（或停/起 runner）后逐一核对样式与文案。
- [ ] 3.3 刷新与轮询：进入加载、手动刷新按钮、15s 轮询、页面不可见时暂停并恢复即刻补拉；空池展示"尚未有 Worker 上报心跳"引导。验证：清空实例表后刷新看到空态；切到其他标签页再回来确认数据立即更新。
- [ ] 3.4 资源缺失呈现：`cpu_usage`/`memory_usage` 为 `null` 时显示"未知"，不出进度条也不显示 0。验证：临时把某实例资源字段置空，页面显示"未知"。

## 4. Run 列表增强

- [ ] 4.1 后端 `GET /runs` 增加 `worker_id`、`input_tokens`、`output_tokens`（对当前页 run 集合一次性 `group by run_id` 聚合 `llm_call`）。验证：集成测试断言 Token 等于该 run 的模型调用之和、无模型调用时为 0/空、无 Worker 归属时为 null。
- [ ] 4.2 后端 `GET /runs` 增加 `q`（运行标识包含匹配，大小写不敏感）与 `start`/`end` 时间范围参数。验证：集成测试断言 `q` 命中/不命中、时间范围过滤正确、总数随筛选变化。
- [ ] 4.3 前端 `RunListView` 增加 Worker、Token、版本标识三列，以及"运行 ID"搜索框与时间范围筛选；缺失值显示占位符而非 0。验证：与接口返回逐行比对；搜索后分页总数同步变化。

## 5. 导航与路由权限

- [ ] 5.1 导航"运行"组插入"Worker 管理"（`role: platform_admin`），`activeMenu` 覆盖 `/workers`。验证：平台管理员看到 1/5/4/1；租户管理员看到 1/5/3/1 且顺序不变。
- [ ] 5.2 路由守卫：`/workers` 在缺少平台管理员身份时跳转无权页；直接访问不渲染任何实例数据。验证：租户管理员手动访问 `/workers` 落到无权页，且无数据闪现。

## 6. 契约、文档与回归

- [ ] 6.1 重新生成 `backend/openapi.json` 与 `frontend/src/api/schema.d.ts`。验证：`npm run gen:api` 后 `npx vue-tsc --noEmit` 未引入新的类型错误（既有 `SecretListView.vue` 报错除外）。
- [ ] 6.2 后端回归：`pytest tests/unit tests/integration` 与改动文件 `ruff check` 通过。验证：命令输出（既有失败项单独说明）。
- [ ] 6.3 文档：`README.md` 补充 Worker 管理说明（仅平台管理员可见、资源采样依赖 `psutil`、15s 刷新）与 API 概览新增 `/workers`。验证：按文档可复现页面数据。

## 7. 集成验收

- [ ] 7.1 端到端：起 API + outbox + runner，提交一条异步运行，观察 Worker 卡片执行中数量从 0→1→0、心跳持续更新。验证：页面对照 `GET /workers` 返回。
- [ ] 7.2 权限回归：租户管理员既看不到入口，直连接口也拿不到数据；平台管理员两条路径都正常。验证：两种账号各走一遍入口点击与直接访问。

## Workflow follow-up

- 评审通过后归档本变更，确认 `console/worker-management`（新建）、`console/navigation`、`console/run-management`、`execution/worker-runtime` 四个主规格已同步。
- 遗留项：列表"版本号"（如 `v7`）仍需跨上下文解析，暂显示版本标识短码；如后续需要，另开变更引入版本查询端口。
