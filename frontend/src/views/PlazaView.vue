<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { describeError } from '@/api/client'
import { listPlazaAgents, type PlazaAgent } from '@/api/endpoints'
import AgentAvatar from '@/components/AgentAvatar.vue'

const PAGE_SIZE = 12

const router = useRouter()
const agents = ref<PlazaAgent[]>([])
const total = ref(0)
const page = ref(1)
const loading = ref(false)
const error = ref<string | null>(null)
let requestToken = 0

async function load(): Promise<void> {
  const token = ++requestToken
  loading.value = true
  error.value = null
  try {
    const result = await listPlazaAgents({ page: page.value, page_size: PAGE_SIZE })
    if (token !== requestToken) return
    agents.value = result.items
    total.value = result.total
  } catch (err) {
    if (token !== requestToken) return
    agents.value = []
    total.value = 0
    error.value = describeError(err)
  } finally {
    if (token === requestToken) loading.value = false
  }
}

function changePage(next: number): void {
  page.value = next
  window.scrollTo({ top: 0 })
  void load()
}

function openAgent(agent: PlazaAgent): void {
  void router.push({ path: '/playground', query: { agentId: agent.id, env: 'PROD' } })
}

function onCardClick(agent: PlazaAgent, event: MouseEvent): void {
  if (event.target instanceof Element && event.target.closest('a, button')) return
  openAgent(agent)
}

function formatTime(value: string): string {
  return new Date(value).toLocaleString()
}

onMounted(load)
</script>

<template>
  <div class="plaza-page">
    <div class="page-head">
      <div>
        <h2 class="page-title">Agent 广场</h2>
        <p class="page-description">选择已发布的 Agent，进入调试台开始对话。</p>
      </div>
      <el-button :loading="loading" @click="load">刷新</el-button>
    </div>

    <el-alert v-if="error" type="error" show-icon :closable="false" class="error-box">
      <template #title>
        <div class="error-title">
          <span>{{ error }}</span>
          <el-button size="small" @click="load">重试</el-button>
        </div>
      </template>
    </el-alert>

    <div v-loading="loading" class="plaza-body">
      <el-empty
        v-if="!loading && !error && !agents.length"
        description="当前暂无可用的 Agent。管理员可在「Agent 管理」中将 PROD 已发布的 Agent 上架。"
      >
        <el-button type="primary" @click="router.push('/agents')">前往 Agent 管理</el-button>
      </el-empty>

      <template v-if="agents.length">
        <div class="agent-grid" :aria-busy="loading">
          <article
            v-for="agent in agents"
            :key="agent.id"
            class="agent-card"
            @click="onCardClick(agent, $event)"
            @keydown.space.prevent.self="openAgent(agent)"
          >
            <div class="card-heading">
              <AgentAvatar :avatar-key="agent.avatar_key" :size="44" decorative />
              <h3 class="agent-title" :title="agent.name">{{ agent.name }}</h3>
            </div>
            <p v-if="agent.description?.trim()" class="agent-description">{{ agent.description.trim() }}</p>
            <div class="card-footer">
              <span class="published-time" :title="formatTime(agent.prod_released_at)">{{ formatTime(agent.prod_released_at) }}</span>
              <router-link :to="{ path: '/playground', query: { agentId: agent.id, env: 'PROD' } }" class="start-chat">
                开始对话<span aria-hidden="true"> →</span>
              </router-link>
            </div>
          </article>
        </div>

        <div v-if="total > PAGE_SIZE" class="pager">
          <el-pagination
            :current-page="page"
            :page-size="PAGE_SIZE"
            :total="total"
            layout="total, prev, pager, next"
            background
            @current-change="changePage"
          />
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 20px;
}

.page-title {
  margin: 0;
}

.page-description {
  margin: 6px 0 0;
  color: #667085;
  font-size: 13px;
}

.error-box {
  margin-bottom: 16px;
}

.error-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.plaza-body {
  min-height: 220px;
}

.agent-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 310px), 1fr));
  gap: 14px;
}

.agent-card {
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 18px;
  border: 1px solid #e5eaf1;
  border-radius: 12px;
  background: #ffffff;
  box-shadow: 0 1px 2px rgb(29 42 70 / 3%);
  cursor: pointer;
  transition: border-color 0.2s, box-shadow 0.2s;
}

.agent-card:hover {
  border-color: #a5b3d2;
  box-shadow: 0 4px 14px rgb(60 79 122 / 8%);
}

.agent-card:focus-within {
  border-color: #879df4;
}

.card-heading {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.agent-title {
  display: -webkit-box;
  min-width: 0;
  margin: 0;
  color: #1f2430;
  font-size: 16px;
  font-weight: 650;
  line-height: 1.5;
  overflow: hidden;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.agent-description {
  display: -webkit-box;
  margin: 12px 0 0;
  font-size: 13px;
  line-height: 1.65;
  color: #556278;
  overflow: hidden;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.card-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 12px;
  margin-top: auto;
  padding-top: 14px;
  font-size: 12px;
  line-height: 1.5;
}

.agent-card .card-heading + .card-footer {
  margin-top: 14px;
}

.published-time {
  min-width: 0;
  color: #8490a5;
  overflow-wrap: anywhere;
}

.start-chat {
  flex-shrink: 0;
  margin-left: auto;
  padding: 4px 0;
  border-radius: 3px;
  color: #405db6;
  font-weight: 500;
  text-decoration: none;
}

.start-chat:hover {
  color: #28489e;
  text-decoration: underline;
  text-underline-offset: 3px;
}

.start-chat::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: 12px;
}

.start-chat:focus-visible {
  outline: none;
}

.agent-card:has(.start-chat:focus-visible) {
  outline: 2px solid #4f7cff;
  outline-offset: 3px;
}

.pager {
  display: flex;
  justify-content: flex-end;
  padding-top: 20px;
}

@media (max-width: 640px) {
  .page-head {
    align-items: flex-start;
  }

  .agent-grid {
    grid-template-columns: 1fr;
  }
}

@media (prefers-reduced-motion: reduce) {
  .agent-card {
    transition: none;
  }

  .agent-card:hover {
    box-shadow: 0 1px 2px rgb(29 42 70 / 3%);
  }
}
</style>
