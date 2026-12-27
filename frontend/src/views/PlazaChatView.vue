<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { describeError } from '@/api/client'
import { invokeAgent, listPlazaAgents, type PlazaAgent } from '@/api/endpoints'
import AgentAvatar from '@/components/AgentAvatar.vue'

interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  error?: boolean
}

const PAGE_SIZE = 100

const route = useRoute()
const router = useRouter()
const agentId = computed(() => String(route.params.agentId ?? ''))

const agent = ref<PlazaAgent | null>(null)
const loadingAgent = ref(true)
const agentError = ref<string | null>(null)

const messages = ref<ChatMessage[]>([])
const draft = ref('')
const sending = ref(false)
const chatError = ref<string | null>(null)
/** 仅用于串联当前浏览器内的多轮对话；不暴露运行标识、环境或版本细节。 */
const sessionId = ref<string | null>(null)
const scrollContainer = ref<HTMLElement | null>(null)

async function resolveAgent(): Promise<void> {
  loadingAgent.value = true
  agentError.value = null
  try {
    // 只读取广场公开列表，不访问管理端详情或调试接口。
    let page = 1
    let total = 1
    while ((page - 1) * PAGE_SIZE < total) {
      const result = await listPlazaAgents({ page, page_size: PAGE_SIZE })
      total = result.total
      const found = result.items.find((item) => item.id === agentId.value)
      if (found) {
        agent.value = found
        return
      }
      page += 1
    }
    agent.value = null
    agentError.value = '该 Agent 未上架或已下架，暂不可使用。'
  } catch (err) {
    agentError.value = describeError(err)
  } finally {
    loadingAgent.value = false
  }
}

function newSession(): void {
  sessionId.value = null
  messages.value = []
  draft.value = ''
  chatError.value = null
}

async function scrollToBottom(): Promise<void> {
  await nextTick()
  const el = scrollContainer.value
  if (el) el.scrollTop = el.scrollHeight
}

async function send(): Promise<void> {
  const question = draft.value.trim()
  if (!question || sending.value || !agent.value) return
  draft.value = ''
  chatError.value = null
  messages.value.push({ id: crypto.randomUUID(), role: 'user', content: question })
  sending.value = true
  await scrollToBottom()
  if (!sessionId.value) sessionId.value = crypto.randomUUID()
  try {
    const result = await invokeAgent(agent.value.id, {
      env: 'PROD',
      input: { question },
      session_id: sessionId.value,
    })
    if (result.status === 'SUCCESS' && result.output) {
      messages.value.push({ id: crypto.randomUUID(), role: 'assistant', content: result.output })
    } else {
      const reason = String(result.error?.message ?? '本次对话未返回有效回答，请重试。')
      chatError.value = reason
      messages.value.push({ id: crypto.randomUUID(), role: 'assistant', content: reason, error: true })
    }
  } catch (err) {
    const reason = describeError(err)
    chatError.value = reason
    messages.value.push({ id: crypto.randomUUID(), role: 'assistant', content: reason, error: true })
  } finally {
    sending.value = false
    await scrollToBottom()
  }
}

onMounted(resolveAgent)
</script>

<template>
  <div v-loading="loadingAgent" class="plaza-chat">
    <header class="chat-header">
      <div class="header-left">
        <el-button link @click="router.push('/plaza')">← 返回广场</el-button>
        <template v-if="agent">
          <AgentAvatar :avatar-key="agent.avatar_key" :size="40" decorative />
          <div class="agent-meta">
            <div class="agent-name">{{ agent.name }}</div>
            <div v-if="agent.description?.trim()" class="agent-desc">{{ agent.description.trim() }}</div>
          </div>
        </template>
      </div>
      <el-button :disabled="!messages.length || sending" @click="newSession">新对话</el-button>
    </header>

    <div v-if="agentError" class="chat-empty">
      <el-empty :description="agentError" />
    </div>

    <template v-else-if="agent">
      <div ref="scrollContainer" class="message-list">
        <div v-if="!messages.length" class="welcome">
          <AgentAvatar :avatar-key="agent.avatar_key" :size="64" decorative />
          <h3>与 {{ agent.name }} 对话</h3>
          <p>输入你的问题，开始使用这个已发布的正式 Agent。</p>
        </div>
        <div
          v-for="message in messages"
          :key="message.id"
          class="message-row"
          :class="message.role"
        >
          <div class="bubble" :class="{ 'is-error': message.error }">{{ message.content }}</div>
        </div>
        <div v-if="sending" class="message-row assistant">
          <div class="bubble is-pending">正在回复…</div>
        </div>
      </div>

      <footer class="composer">
        <el-alert
          v-if="chatError"
          type="error"
          :title="chatError"
          show-icon
          :closable="false"
          class="composer-error"
        />
        <div class="composer-row">
          <el-input
            v-model="draft"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="请输入你的问题…（Enter 发送，Shift+Enter 换行）"
            :disabled="sending"
            @keydown.enter.exact.prevent="send"
          />
          <el-button type="primary" :loading="sending" :disabled="!draft.trim()" @click="send">
            发送
          </el-button>
        </div>
      </footer>
    </template>
  </div>
</template>

<style scoped>
.plaza-chat {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 100px);
  min-height: 480px;
  background: #f7f9fc;
}

.chat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 24px;
  border-bottom: 1px solid #e5eaf1;
  background: #ffffff;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 16px;
  min-width: 0;
}

.agent-meta {
  min-width: 0;
}

.agent-name {
  color: #1f2430;
  font-size: 16px;
  font-weight: 650;
}

.agent-desc {
  margin-top: 2px;
  color: #667085;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chat-empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}

.message-list {
  flex: 1;
  overflow-y: auto;
  padding: 24px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.welcome {
  margin: auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  color: #667085;
}

.welcome h3 {
  margin: 14px 0 6px;
  color: #1f2430;
  font-size: 18px;
}

.welcome p {
  margin: 0;
  font-size: 13px;
}

.message-row {
  display: flex;
}

.message-row.user {
  justify-content: flex-end;
}

.message-row.assistant {
  justify-content: flex-start;
}

.bubble {
  max-width: min(72%, 760px);
  padding: 12px 16px;
  border-radius: 12px;
  font-size: 14px;
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.message-row.user .bubble {
  background: #405db6;
  color: #ffffff;
  border-bottom-right-radius: 4px;
}

.message-row.assistant .bubble {
  background: #ffffff;
  color: #1f2430;
  border: 1px solid #e5eaf1;
  border-bottom-left-radius: 4px;
}

.bubble.is-error {
  border-color: #f3b6b6;
  color: #a02626;
}

.bubble.is-pending {
  color: #8490a5;
}

.composer {
  padding: 16px 24px 20px;
  border-top: 1px solid #e5eaf1;
  background: #ffffff;
}

.composer-error {
  margin-bottom: 10px;
}

.composer-row {
  display: flex;
  align-items: flex-end;
  gap: 12px;
}
</style>
