import { createRouter, createWebHistory } from 'vue-router'

import { useSessionStore } from '@/stores/session'

declare module 'vue-router' {
  interface RouteMeta {
    title?: string
    permission?: string
  }
}

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      // 默认落在工作台；没有运行读取权限的用户回到 Agent 管理，避免直接撞权限拦截
      path: '/',
      redirect: () => (useSessionStore().can('run:read') ? '/dashboard' : '/agents'),
    },
    {
      path: '/dashboard',
      name: 'dashboard',
      component: () => import('@/views/DashboardView.vue'),
      meta: { title: '工作台', permission: 'run:read' },
    },
    {
      path: '/monitoring',
      name: 'monitoring',
      component: () => import('@/views/MonitoringView.vue'),
      meta: { title: '监控中心', permission: 'run:read' },
    },
    {
      path: '/evaluation',
      name: 'evaluation',
      component: () => import('@/views/EvaluationView.vue'),
      meta: { title: '评估中心', permission: 'evaluation:read' },
    },
    {
      path: '/plaza',
      name: 'plaza',
      component: () => import('@/views/PlazaView.vue'),
      meta: { title: 'Agent 广场', permission: 'agent:read' },
    },
    {
      path: '/plaza/:agentId',
      name: 'plaza-chat',
      component: () => import('@/views/PlazaChatView.vue'),
      meta: { title: 'Agent 对话', permission: 'agent:invoke' },
    },
    {
      path: '/agents',
      name: 'agents',
      component: () => import('@/views/AgentListView.vue'),
      meta: { title: 'Agent 管理', permission: 'agent:read' },
    },
    {
      path: '/agents/:agentId/versions',
      name: 'agent-versions',
      component: () => import('@/views/AgentVersionsView.vue'),
      meta: { title: '版本与快照', permission: 'agent:read' },
    },
    {
      path: '/agents/:agentId/invoke',
      name: 'agent-invoke',
      component: () => import('@/views/InvocationConsoleView.vue'),
      meta: { title: 'Agent 试调', permission: 'agent:invoke' },
    },
    {
      path: '/agents/:agentId',
      name: 'agent-detail',
      component: () => import('@/views/AgentDetailView.vue'),
      meta: { title: 'Agent 详情', permission: 'agent:read' },
    },
    {
      path: '/prompts',
      name: 'prompts',
      component: () => import('@/views/PromptListView.vue'),
      meta: { title: 'Prompt 管理' },
    },
    {
      path: '/prompts/:promptId',
      name: 'prompt-detail',
      component: () => import('@/views/PromptDetailView.vue'),
      meta: { title: 'Prompt 详情' },
    },
    {
      path: '/tools',
      name: 'tools',
      component: () => import('@/views/ToolListView.vue'),
      meta: { title: '工具管理' },
    },
    {
      path: '/tools/:toolId',
      name: 'tool-detail',
      component: () => import('@/views/ToolDetailView.vue'),
      meta: { title: '工具详情' },
    },
    {
      path: '/skills',
      name: 'skills',
      component: () => import('@/views/SkillListView.vue'),
      meta: { title: 'Skill 管理', permission: 'skill:read' },
    },
    {
      path: '/skills/:skillId',
      name: 'skill-detail',
      component: () => import('@/views/SkillDetailView.vue'),
      meta: { title: 'Skill 详情', permission: 'skill:read' },
    },
    {
      path: '/mcp-servers/:serverId',
      name: 'mcp-server-detail',
      component: () => import('@/views/McpServerDetailView.vue'),
      meta: { title: '接入点详情' },
    },
    {
      path: '/models',
      name: 'models',
      component: () => import('@/views/ModelConfigView.vue'),
      meta: { title: '模型配置', permission: 'model:read' },
    },
    {
      path: '/runs',
      name: 'runs',
      component: () => import('@/views/RunListView.vue'),
      meta: { title: '运行管理', permission: 'run:read' },
    },
    {
      path: '/runs/:runId',
      name: 'run-detail',
      component: () => import('@/views/RunDetailView.vue'),
      meta: { title: '运行详情', permission: 'run:read' },
    },
    {
      path: '/secrets',
      name: 'secrets',
      component: () => import('@/views/SecretListView.vue'),
      meta: { title: '凭据管理', permission: 'secret:manage' },
    },
    {
      path: '/releases',
      name: 'releases',
      component: () => import('@/views/ReleaseView.vue'),
      meta: { title: '发布与回滚', permission: 'run:read' },
    },
    {
      path: '/playground',
      name: 'playground',
      component: () => import('@/views/PlaygroundView.vue'),
      meta: { title: '调试台', permission: 'agent:invoke' },
    },
    {
      path: '/workers',
      name: 'workers',
      component: () => import('@/views/WorkerView.vue'),
      meta: { title: 'Worker 管理', permission: 'worker:manage' },
    },
    {
      path: '/system/users',
      name: 'system-users',
      component: () => import('@/views/UserManagementView.vue'),
      meta: { title: '用户管理', permission: 'user:manage' },
    },
    {
      path: '/system/departments',
      name: 'system-departments',
      component: () => import('@/views/DepartmentManagementView.vue'),
      meta: { title: '部门管理', permission: 'department:manage' },
    },
    {
      path: '/system/roles',
      name: 'system-roles',
      component: () => import('@/views/RoleManagementView.vue'),
      meta: { title: '角色管理', permission: 'role:manage' },
    },
    {
      path: '/forbidden',
      name: 'forbidden',
      component: () => import('@/views/ForbiddenView.vue'),
      meta: { title: '无权访问' },
    },
  ],
})

/** 仅登录后检查权限；未登录交给登录页，避免首次导航误判。 */
router.beforeEach((to) => {
  const session = useSessionStore()
  if (!session.token) return true
  const required = to.meta.permission
  if (!required || session.can(required)) return true
  return { name: 'forbidden', query: { from: to.fullPath, need: required } }
})

export default router
