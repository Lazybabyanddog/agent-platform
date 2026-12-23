<script setup lang="ts">
import type { Component } from 'vue'
import { computed, onMounted } from 'vue'
import {
  Collection,
  Cpu,
  Grid,
  Key,
  Memo,
  Monitor,
  Odometer,
  Promotion,
  Tickets,
  Tools,
  TrendCharts,
  User,
} from '@element-plus/icons-vue'
import { useRoute } from 'vue-router'

import LoginCard from '@/components/LoginCard.vue'
import { useSessionStore } from '@/stores/session'
import { ROLE_PLATFORM_ADMIN } from '@/utils/roles'

interface NavItem {
  path: string
  label: string
  icon: Component
  permission?: string
  /** 仅限特定角色可见（例如平台级运维面）；权限点对内置管理员是短路放行的，只能判角色。 */
  role?: string
}

interface NavGroup {
  title: string
  items: NavItem[]
}

const route = useRoute()
const session = useSessionStore()

const activeMenu = computed(() => {
  if (route.path.startsWith('/dashboard')) return '/dashboard'
  if (route.path.startsWith('/monitoring')) return '/monitoring'
  if (route.path.startsWith('/agents')) return '/agents'
  if (route.path.startsWith('/prompts')) return '/prompts'
  if (route.path.startsWith('/runs')) return '/runs'
  if (route.path.startsWith('/tools')) return '/tools'
  // 接入点详情属于工具管理，保持在「工具管理」下高亮
  if (route.path.startsWith('/mcp-servers')) return '/tools'
  if (route.path.startsWith('/skills')) return '/skills'
  if (route.path.startsWith('/models')) return '/models'
  if (route.path.startsWith('/workers')) return '/workers'
  return route.path
})

const navGroups: NavGroup[] = [
  {
    title: '工作台',
    items: [{ path: '/dashboard', label: '工作台', icon: Odometer, permission: 'run:read' }],
  },
  {
    title: '能力目录',
    items: [
      { path: '/agents', label: 'Agent 列表', icon: User, permission: 'agent:read' },
      { path: '/prompts', label: 'Prompt 管理', icon: Memo },
      { path: '/tools', label: '工具管理', icon: Tools },
      { path: '/skills', label: 'Skill 管理', icon: Collection, permission: 'skill:read' },
      { path: '/models', label: '模型配置', icon: Cpu, permission: 'model:read' },
      { path: '/secrets', label: '凭据管理', icon: Key, permission: 'secret:manage' },
    ],
  },
  {
    title: '运行',
    items: [
      { path: '/runs', label: '运行管理', icon: Tickets, permission: 'run:read' },
      // 跨租户资源，只对平台管理员开放；隐藏后其余入口顺序不变
      { path: '/workers', label: 'Worker 管理', icon: Grid, role: ROLE_PLATFORM_ADMIN },
      { path: '/releases', label: '发布与回滚', icon: Promotion, permission: 'run:read' },
      { path: '/playground', label: '调试台', icon: Monitor, permission: 'agent:invoke' },
    ],
  },
  {
    title: '可观测性',
    items: [{ path: '/monitoring', label: '监控中心', icon: TrendCharts, permission: 'run:read' }],
  },
]

const visibleNavGroups = computed(() =>
  navGroups
    .map((group) => ({
      ...group,
      items: group.items.filter(
        (item) =>
          (!item.permission || session.can(item.permission)) &&
          (!item.role || session.hasRole(item.role)),
      ),
    }))
    .filter((group) => group.items.length > 0),
)

/** 只有精确命中一级入口的页面才在面包屑上展示图标；二级详情页无对应侧栏入口，保持纯文字。 */
const activeNavItem = computed<NavItem | undefined>(() => {
  for (const group of navGroups) {
    const matched = group.items.find((item) => item.path === route.path)
    if (matched) return matched
  }
  return undefined
})

onMounted(async () => {
  await session.restore()
})
</script>

<template>
  <el-container v-if="!session.token" class="shell shell-login">
    <el-main class="content">
      <LoginCard />
    </el-main>
  </el-container>

  <el-container v-else class="shell">
    <el-aside width="220px" class="sidebar">
      <div class="brand">
        <span class="brand-mark">AP</span>
        <div>
          <div class="brand-title">Agent 中台</div>
          <div class="brand-sub">Foundation Console</div>
        </div>
      </div>
      <el-menu :default-active="activeMenu" router class="nav">
        <el-menu-item-group
          v-for="group in visibleNavGroups"
          :key="group.title"
          :title="group.title"
        >
          <el-menu-item v-for="item in group.items" :key="item.path" :index="item.path">
            <el-icon><component :is="item.icon" /></el-icon>
            <span>{{ item.label }}</span>
          </el-menu-item>
        </el-menu-item-group>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="topbar">
        <div class="topbar-left">
          <span class="crumb">
            <el-icon v-if="activeNavItem"><component :is="activeNavItem.icon" /></el-icon>
            <span>{{ route.meta.title ?? '' }}</span>
          </span>
        </div>
        <div class="topbar-right">
          <span class="user">{{ session.displayName }}</span>
          <el-button link type="primary" @click="session.signOut()">退出</el-button>
        </div>
      </el-header>
      <el-main class="content">
        <router-view :key="route.path" />
      </el-main>
    </el-container>
  </el-container>
</template>

<style scoped>
.shell {
  height: 100vh;
}

.shell-login {
  background: #f6f7fb;
}

.sidebar {
  background: #14161c;
  border-right: 1px solid #23262f;
  display: flex;
  flex-direction: column;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 18px 16px;
  color: #f5f7fa;
}

.brand-mark {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border-radius: 8px;
  background: linear-gradient(135deg, #4f7cff, #7a5cff);
  font-weight: 700;
  font-size: 13px;
}

.brand-title {
  font-size: 14px;
  font-weight: 600;
}

.brand-sub {
  font-size: 11px;
  color: #7d8598;
}

.nav {
  border-right: none;
  background: transparent;
  --el-menu-bg-color: transparent;
  --el-menu-text-color: #b6bdcf;
  --el-menu-hover-bg-color: #1d2029;
  --el-menu-active-color: #ffffff;
}

.nav :deep(.el-menu-item .el-icon) {
  width: 18px;
  height: 16px;
  margin-right: 10px;
  font-size: 16px;
}

.nav :deep(.el-menu-item-group__title) {
  padding: 14px 16px 6px;
  font-size: 11px;
  line-height: 1.4;
  letter-spacing: 0.08em;
  color: #6f7789;
}

.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #e8eaf0;
  background: #ffffff;
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 12px;
}

.topbar-right {
  display: flex;
  align-items: center;
  gap: 12px;
}

.crumb {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  color: #1f2430;
}

.crumb :deep(.el-icon) {
  width: 16px;
  height: 16px;
  font-size: 16px;
}

.user {
  font-size: 12px;
  color: #5a6478;
}

.content {
  background: #f6f7fb;
}
</style>
