# 评估中心前端浏览器冒烟核对记录（任务 5.3 / 5.6）

- 核对环境：开发库 `agent_platform`、后端 `http://127.0.0.1:8010`（--reload 已加载最新路由）、Vite dev server `http://127.0.0.1:5172`、系统 Chrome（Playwright `chromium` headless 驱动）。
- 核对方式：真实登录接口签发 Token + `/auth/me` 拉取真实权限，三种权限矩阵分别开启独立浏览器 Context 核对，全程监听网络请求中的 `/api/v1/evaluation/*` 调用并收集 `pageerror` 异常。
- 报告与运行数据来源：通过真实 `POST /evaluation/runs`、`/rerun` 接口创建批次后由 `CoordinatorService` 调度、规则评分引擎落分生成（非 mock 接口）。

## 核对账号矩阵

| 角色 | 账号 | 权限集合 |
| --- | --- | --- |
| 全权限管理员 | `admin@example.com` | 全部权限（含 `evaluation:read`、`evaluation:*:manage`、`run:read`） |
| 评估只读用户 | `eval-readonly@example.com` | 仅 `['evaluation:read']` |
| 无评估读取权限用户 | `eval-noperm@example.com` | `[]`（无 `evaluation:read`） |

## 自动化断言结果（34/34 通过）

| # | 核对项 | 结果 | 关键观测 |
| --- | --- | --- | --- |
| 1 | 侧栏分组顺序为 6 组（工作台/能力目录/运行/可观测性/评估/系统管理） | PASS | ["工作台","能力目录","运行","可观测性","评估","系统管理"] |
| 2 | 「评估」组仅 1 个入口「评估中心」 | PASS |  |
| 3 | 顶栏面包屑标题与一级入口图标一致 | PASS | 评估中心 |
| 4 | 点击评分器 Tab 同步路由 query tab=scorers | PASS | http://127.0.0.1:5172/evaluation?tab=scorers |
| 5 | 刷新后仍停留在评分器 Tab | PASS |  |
| 6 | 评分器列表/详情/版本列表可查看 | PASS |  |
| 7 | 未知算子导致生成版本失败显示具体规则字段且编辑文本保持不变 | PASS | 评分器规则配置不合法，请检查规则明细（rules.checks[0].type: unknown rule operator 'unknown_op_bad'） |
| 8 | 重复生成评分器版本提示 SCORER_UNCHANGED 无差异文案 | PASS | 评分器与最新版本没有差异，无需生成新版本  scorer version has no changes |
| 9 | 数据集视图同时展示当前用例与版本列表且不展示在线抽样入口 | PASS |  |
| 10 | 生成版本失败（无差异）显示原因且保留未保存本地编辑 | PASS | 数据集与最新版本没有差异，无需生成新版本（content_hash: unchanged） content_hash / unchanged |
| 11 | 分区冲突失败指出冲突用例 key 且保留全部未保存编辑 | PASS | 冲突用例 key「conflict-key」 → partitions / case_id=01a2ba3f-e60e-7000-8198-0370a7167724 / case cannot belong to both tuning and validation |
| 12 | 多维差异未勾选 allow_multi_diff 被拒并展示差异清单且保留草稿 | PASS | 候选差异维度不符合约束，可勾选允许多维差异后重试（allow_multi_diff: multiple diff dimensions require allow_multi_diff=true） allow_multi_diff / 差异维度: model, prompt / multiple diff dimensions require allow_multi_diff=true |
| 13 | 提交有效对照后新增运行批次（多维差异仍允许带 allow_multi_diff 需勾选） | PASS | alertCount=1 |
| 14 | 非终态详情显示取消入口与失败分类/进度汇总 | PASS | 运行 01a2ba40… 待执行 取消 查看报告 单元总数	10	已处理	0（完成 0 / 失败 0）	进行中	待执行 10 / 执行 0 / 评分 0 差异维度	model, prompt （已允许多维差异）	预算	units=不限 / |
| 15 | 取消二次确认后已请求取消（终态后隐藏取消按钮） | PASS |  |
| 16 | 终态运行详情隐藏取消按钮并显示复跑与查看报告入口 | PASS | cancel=0, rerun=1 |
| 17 | 单元展开含输入唯一键注入值、评分依据 evidence 与执行详情跳转（有 run:read） | PASS |  |
| 18 | 查看报告按钮跳转 tab=reports 并加载对应批次报告 | PASS |  |
| 19 | 报告验收集通过率与后端实时聚合 API 完全一致 | PASS | 80.00% vs 80.00% |
| 20 | 调参集独立统计单独展示 | PASS |  |
| 21 | 报告展示成本耗时、标签分母重叠说明与失败分类计数 | PASS |  |
| 22 | 失败与未通过样例下钻关联评分依据与期望行为 | PASS |  |
| 23 | 复跑报告明确标注复跑来源并支持跳转来源运行 | PASS |  |
| 24 | 同批候选对比返回 compatible=true 并展示并列指标与单组失败清单（pass-2） | PASS |  |
| 25 | 跨评分器版本对比 compatible=false 只渲染版本不一致原因且不渲染指标表/差异数字 | PASS | tables=0 |
| 26 | 管理员页面运行期间无未捕获 Vue/JS 异常 | PASS |  |
| 27 | 只读用户侧栏仅显示有权限的「评估」组而隐藏空「系统管理」「可观测性」 | PASS |  |
| 28 | 只读用户数据集页隐藏新建/保存/生成版本入口 | PASS |  |
| 29 | 只读用户评分器新建/编辑/生成版本按钮均隐藏，配置与历史版本可查看 | PASS |  |
| 30 | 只读用户发起按钮隐藏、复跑禁用（无 run:manage） | PASS |  |
| 31 | 只读用户报告页可查看指标与失败样例且无执行详情跳转按钮 | PASS |  |
| 32 | 只读用户页面无未捕获 JS 异常 | PASS |  |
| 33 | 无 evaluation:read 用户直接访问 /evaluation 被重定向到 ForbiddenView 且侧栏无评估入口 | PASS | http://127.0.0.1:5172/forbidden?from=/evaluation?tab=reports&need=evaluation:read |
| 34 | 无 evaluation:read 用户全程 0 次 /api/v1/evaluation/* 数据请求 | PASS | requests=0 |

## 核对过程中发现并修复的前端问题

1. `ScorerPanel.vue` 编辑保存时误提交 `name` 字段，后端 `scorer_service.edit` 不允许修改名称导致 `field cannot be edited`；已改为编辑仅提交 `type/rules/prompt_template/check_scope/min_score/max_score`，编辑态名称输入框置灰并提示。
2. `ScorerPanel.vue` 生成版本遇到 `SCORER_INVALID`（如未知算子）时原先仅单行提示，现逐条展示 `rules.checks[i].field` 字段定位列表，且保留已保存/已输入规则文本。
3. `DatasetPanel.vue` 补充「当前内容存在未生成版本的改动」标识，生成版本遇到 `DATASET_VERSION_INVALID` 时将 `case_id` 映射为具体冲突用例 key 展示，且完整保留所有本地未保存草稿。

截图存档于执行机 `%TEMP%/eval-ui-shots/`（`admin-mismatch-only.png`、`readonly-report.png`、`noperm-forbidden.png` 等）。
