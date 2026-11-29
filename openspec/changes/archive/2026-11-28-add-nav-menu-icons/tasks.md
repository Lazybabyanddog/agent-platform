# Tasks

## 1. 导航数据源改造

- [x] 1.1 从 `@element-plus/icons-vue` 具名引入 `User`、`Memo`、`Tools`、`Cpu`、`Key`、`Promotion`、`Monitor`，在 `frontend/src/App.vue` 定义 `NavItem` / `NavGroup` 类型并把平铺的 `navItems` 改写为"能力目录 / 运行"两组，`icon` 设为必填字段；验证：`npm run typecheck` 通过，且临时删掉某一项的 `icon` 会报类型错误。
- [x] 1.2 把权限过滤改为组内过滤并在结果中丢弃 `items` 为空的组；验证：把 session 权限临时限制为仅 `run:read`，侧栏仍显示两个组标题，"能力目录"剩 Prompt 管理 / 工具管理（二者无权限门槛），"运行"剩发布与回滚，后续入口顺序不变。

## 2. 侧栏菜单渲染

- [x] 2.1 模板由直接 `v-for` 菜单项改为 `v-for` 组 + `el-menu-item-group` + 组内 `el-menu-item`，每项在文字前渲染 `<el-icon><component :is="item.icon" /></el-icon>`；验证：`npm run dev` 后侧栏出现两个组标题与 7 个带图标的入口，点击任一项仍能正确路由且高亮切换到该项。
- [x] 2.2 在 `.nav` 作用域内用 `:deep(.el-menu-item .el-icon)` 覆盖图标为固定 18px 宽、16px 高、右间距 10px，并用 `:deep(.el-menu-item-group__title)` 设置组标题字号 11px、letter-spacing、颜色 `#6f7789` 与内边距；验证：浏览器里所有菜单项文字左边缘落在同一竖直基线，组标题在 `#14161c` 深底上清晰可读且不与入口文字混淆。

## 3. 顶栏面包屑图标

- [x] 3.1 在 `App.vue` 中基于 `navGroups` 实现"与当前 `route.path` 精确相等的一级入口"的 computed，命中返回该项 `icon`，未命中返回 `undefined`；验证：`/agents`、`/tools`、`/models` 命中，`/agents/:id`、`/prompts/:id`、`/tools/:id`、`/forbidden` 返回 `undefined`。
- [x] 3.2 `.topbar` 面包屑改为 `inline-flex` 布局（`align-items: center; gap: 8px`，图标 16px），仅在命中时渲染 `<el-icon>`；验证：切到"工具管理"时面包屑图标与侧栏"工具管理"一致，切到某个 Tool 详情页时只显示文字、标题左侧无空白缺口，两个页面来回切换不残留上一个图标。

## 4. 集成验收

- [x] 4.1 运行 `npm run typecheck` 与 `npm run build`，确认无类型错误、无未使用导入、构建产物正常生成。
- [x] 4.2 人工核对四个场景：全权限用户视角、仅 `run:read` 受限视角、二级页面（Agent 详情 / Tool 详情）面包屑、侧栏深色与顶栏白色两种背景下的图标对比度；确认规格 `console/navigation` 的场景全部可见地成立（"空组不留孤立标题"因 Prompt 管理 / 工具管理无权限门槛而当前不可达，已由过滤逻辑保证）。

## Workflow follow-up

- 评审通过后归档变更，将 `console/navigation` 增量合并进 `openspec/specs/console/navigation/spec.md`。
- 归档后核对主规格中该能力的 Purpose 与需求文本是否完整。
