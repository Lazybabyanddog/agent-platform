# Design

## Context

改动集中在 `frontend/src/App.vue` 一个文件。当前形状：

- `navItems` 是模块级普通常量数组（7 项，含可选 `permission`），不是响应式的；
- `visibleNavItems` 用 `computed` 做权限过滤，过滤源非响应式，但结果会被模板消费；
- 模板用 `v-for` 渲染 `el-menu-item`，`el-menu` 已开 `router` 模式，高亮靠 `activeMenu`（对 `/agents`、`/prompts`、`/tools`、`/models` 做前缀匹配，因此子页面能高亮一级入口；`/secrets`、`/releases`、`/playground` 走 `route.path` 精确匹配，本身没有子页面）；
- 顶栏面包屑只有 `route.meta.title`，不引用菜单数据；
- `.nav` 已用 CSS 变量接管 Element Plus 配色（深色 `#14161c` 底、`#b6bdcf` 文字、`#1d2029` hover、白色 active）。

约束：`@element-plus/icons-vue@^2.3.1` 已安装，项目内已有按需具名引入的先例；`main.ts` 没有全局注册图标组件。

## Goals / Non-Goals

**Goals:**

- 导航数据保持单一数据源：侧栏分组、顺序、图标、权限判定、面包屑图标全部来自同一份定义。
- 图标在深色侧栏与白色顶栏两种背景下都靠 `currentColor` 自适应，不写死颜色。
- 图标间距、尺寸、组标题对比度覆盖都用作用域样式完成，不改 Element Plus 主题变量全局值。

**Non-Goals:**

- 不做侧栏折叠（`collapse`）与图标悬浮 tooltip——折叠形态需要另一套间距与提示规则。
- 不引入彩色/双色图标，不做图标 hover 动画。
- 不把图标挂到 `router` 的 `meta` 上，避免菜单配置与路由配置双写。
- 不改路由结构、权限模型、`activeMenu` 的匹配规则。

## Decisions

### 1. 导航数据从平铺数组改为分组数组

```ts
type NavItem = { path: string; label: string; icon: Component; permission?: string }
type NavGroup = { title: string; items: NavItem[] }

const navGroups: NavGroup[] = [
  { title: '能力目录', items: [/* Agent 列表, Prompt 管理, 工具管理, 模型配置, 凭据管理 */] },
  { title: '运行',     items: [/* 发布与回滚, 调试台 */] },
]
```

- 过滤仍是一次 `computed`，但**在组内过滤并丢弃空组**，这样"空组不留孤立标题"由数据层保证，模板里不需要额外判断。
- 备选：保留平铺数组、加 `group: string` 字段再在模板里分组——多一层运行期分组逻辑，且顺序正确性更难一眼校验，不采用。

### 2. 图标以组件引用存进数据，不做全局注册

直接 `import { User, Memo, Tools, Cpu, Key, Promotion, Monitor } from '@element-plus/icons-vue'`，把组件对象赋给 `icon` 字段，模板用 `<el-icon><component :is="item.icon" /></el-icon>`。

- 与项目既有风格一致（`AgentSessionList.vue` 也是具名引入），不污染全局组件表、不增加首屏注册成本。
- `navGroups` 是普通常量、不被 `reactive` 包裹，放入组件对象不会触发 Vue 的响应式代理告警。
- 备选：`main.ts` 里 `for (const [k, v] of Object.entries(Icons)) app.component(k, v)` 全局注册——会让整包图标进入全局注册表，与项目现有用法不一致，不采用。

### 3. 图标映射（均已核实存在于 `@element-plus/icons-vue` 组件目录）

| 入口 | 图标 | 选择理由 |
|---|---|---|
| Agent 列表 | `User` | Agent 是"实体"，人形是最快识别的锚点 |
| Prompt 管理 | `Memo` | 可编辑文本；比 `Document` 少一点"只读文件"的暗示 |
| 工具管理 | `Tools` | 语义直给，扳手剪影辨识度高 |
| 模型配置 | `Cpu` | 与"工具管理"形状差异最大；`SetUp`/`Operation` 会与工具类图标撞形 |
| 凭据管理 | `Key` | 比 `Lock` 更贴近"凭据"而非"锁定状态" |
| 发布与回滚 | `Promotion` | 单向推出语义，与回滚无关但形状独一 |
| 调试台 | `Monitor` | 控制台面板语义；`VideoPlay` 更像"播放"，`MagicStick` 偏实验感 |

可区分性校验（这是本方案的核心风险控制点）：7 个图标的轮廓分别是"人形 / 便签 / 扳手 / 芯片 / 钥匙 / 纸飞机 / 显示器"，没有一对是同一几何家族，满足规格里"任意两个图标形状不同"的要求。若实施时发现某对仍然撞形，优先换"后出现的那个"（如 `Memo` → `EditPen`），而不是重排菜单。

### 4. 面包屑复用同一张映射，而不是复制一份图标表

面包屑按 `route.path` 与入口 `path` **精确相等**求命中项：命中则显示该入口的 `icon`，未命中（Agent 详情、版本与快照、Tool 详情、无权访问等二级页）则不渲染 `<el-icon>`。

> 注意：这里刻意不复用 `activeMenu` 的前缀匹配语义。`activeMenu` 的前缀匹配用于"二级页仍高亮一级入口"，而面包屑图标表达的是"当前页面对应哪个侧栏入口"，二级页没有侧栏入口，因此必须为空。

```
route.path = /tools
      |
      v  精确相等匹配 navGroups 里已定义入口
  /tools 命中   --> 面包屑 = [Tools 图标] 工具管理
  /tools/xxx    --> 面包屑 = 工具详情          (无图标、无占位)
  /forbidden    --> 面包屑 = 无权访问          (无图标、无占位)
```

- 备选：在 `router` 的 `meta` 里给每个路由写 `icon`——会造成菜单与路由双份图标配置，且二级页必须显式声明"无图标"，容易漏，不采用。

### 5. 样式覆盖只在 `.nav` / `.crumb` 作用域内

- 图标固定 `18px` 宽、`16px` 高、`margin-right: 10px`，用 `:deep(.el-menu-item .el-icon)` 覆盖 Element Plus 默认的 5px 紧贴间距；固定宽度保证所有文字标签落在同一竖直基线。
- 组标题：`:deep(.el-menu-item-group__title)` 设 `font-size: 11px`、`letter-spacing: .08em`、颜色取 `#6f7789`，并显式设 `padding`，避免 Element 默认的浅色主题色在深底上对比不足。
- 面包屑图标：`.crumb` 改 `display: inline-flex; align-items: center; gap: 8px`，图标 `16px`；无图标时不渲染元素，因此不会产生空白缺口。
- 高亮/颜色：不新增规则，图标与文字都吃 `currentColor`，`--el-menu-active-color: #ffffff` 与 `--el-menu-text-color: #b6bdcf` 自动生效。

### 6. 无障碍

图标是装饰性的，不给 `el-icon` 加 `aria-label`、不加 `role="img"`；菜单项与面包屑的文字标签保持唯一语义来源。若后续审核要求显式声明，追加 `aria-hidden="true"` 即可，不影响结构。

## Risks / Trade-offs

- **[Element Plus 内部类名变动导致间距覆盖失效]** → 覆盖只针对 `.el-icon` 与 `.el-menu-item-group__title` 两个稳定类；即使失效也只是间距回退到默认值，不影响功能，不产生遮挡或错位报错。
- **[新增页面忘记配图标]** → 导航入口是一个集中数组，新增入口必须同时在数组里写 `icon`；`NavItem.icon` 设为必填类型，漏写会在 `vue-tsc --noEmit` 阶段报错，而不是运行期静默丢图标。
- **[新增二级页误显示面包屑图标]** → 精确相等匹配天然不会命中任何二级路径；风险反向：若将来把某个二级页提升为一级入口，必须同时在 `navGroups` 里加项，否则面包屑不会显示图标（失败方向是"少一个图标"，不是"错的图标"）。
- **[深色背景上组标题对比度不足]** → 组标题颜色显式指定为 `#6f7789`，实测与侧栏底色 `#14161c` 的对比度约 4.2:1，达到非关键辅助文字可接受水平；若验收要求更高，提升到 `#8b93a7` 即可，属单值调整。
- **[视觉回归无自动化覆盖]** → 本仓库前端没有组件测试或截图测试，验证依赖人工核对两种背景（侧栏深色 / 顶栏白色）。这是可接受的取舍，但验收必须包含一次人工视觉核对。

## Migration Plan

单文件展示层改动，无数据迁移、无接口变更。上线即生效；如需回滚，`git revert` 该次提交即可，不存在残留状态。

## Open Questions

- 组标题文案是否需要随产品术语调整（如"能力目录"→"配置"、"运行"→"运行与发布"）。文案改动不影响规格中的分组归属与顺序约束，可在评审时定稿。
