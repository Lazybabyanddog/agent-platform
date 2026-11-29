<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { ApiError, describeError } from '@/api/client'
import {
  deleteMcpServer,
  getMcpServer,
  listMcpServerTools,
  probeMcpServer,
  type McpServer,
  type McpServerTool,
  type RiskLevel,
} from '@/api/endpoints'
import McpImportWizard from '@/components/tool/McpImportWizard.vue'
import McpServerForm from '@/components/tool/McpServerForm.vue'
import { useSessionStore } from '@/stores/session'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()

const serverId = computed(() => String(route.params.serverId ?? ''))

const server = ref<McpServer | null>(null)
const tools = ref<McpServerTool[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const statusCode = ref<number | null>(null)
const probing = ref(false)
const deleting = ref(false)
const formVisible = ref(false)
const importVisible = ref(false)

const canManage = computed(() => session.can('tool:manage'))
const unGranted = computed(() => tools.value.filter((item) => !item.granted).length)

const AUTH_LABELS: Record<string, string> = {
  none: '无鉴权',
  bearer: 'Bearer Token',
  header: '自定义 Header',
}

function riskType(risk: RiskLevel | null): 'success' | 'warning' | 'danger' | 'info' {
  if (risk === 'HIGH') return 'danger'
  if (risk === 'WRITE') return 'warning'
  if (risk === 'READ_ONLY') return 'success'
  return 'info'
}

function formatTime(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString() : '—'
}

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  statusCode.value = null
  try {
    const [detail, related] = await Promise.all([
      getMcpServer(serverId.value),
      listMcpServerTools(serverId.value),
    ])
    server.value = detail
    tools.value = related
  } catch (err) {
    if (err instanceof ApiError) statusCode.value = err.status
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

async function probe(): Promise<void> {
  if (!server.value) return
  probing.value = true
  try {
    const result = await probeMcpServer(server.value.id)
    server.value.latest_probe = {
      verdict: result.verdict,
      created_at: result.created_at,
      latency_ms: result.latency_ms,
      tool_count: result.tool_count,
    }
    if (result.verdict === 'OK') {
      ElMessage.success(`探活通过：远端 ${result.tool_count} 个工具，${result.latency_ms}ms`)
    } else {
      ElMessage.warning(`探活未通过：${result.error_summary ?? result.verdict}`)
    }
  } catch (err) {
    ElMessage.error(describeError(err))
  } finally {
    probing.value = false
  }
}

async function onSaved(saved: McpServer): Promise<void> {
  server.value = saved
  // 编辑可能改了地址：关联工具的 url_drift 提示随之变化
  await load()
}

async function onImported(): Promise<void> {
  await load()
}

async function remove(): Promise<void> {
  if (!server.value) return
  const target = server.value
  try {
    await ElMessageBox.confirm(
      `删除接入点「${target.code}」后：编码可复用；已导入的 ${target.tool_count} 个工具及其版本、历史调用都保留，只是来源关联置空。确定删除？`,
      '删除接入点',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  deleting.value = true
  try {
    await deleteMcpServer(target.id)
    ElMessage.success(`已删除接入点 ${target.code}`)
    await router.push('/tools')
  } catch (err) {
    ElMessage.error(describeError(err))
  } finally {
    deleting.value = false
  }
}

onMounted(load)
</script>

<template>
  <div v-loading="loading">
    <el-page-header class="breadcrumb" @back="router.push('/tools')">
      <template #content>
        <span class="title">{{ server?.name ?? '接入点' }}</span>
        <el-tag v-if="server" class="tag" size="small" effect="plain">{{ server.code }}</el-tag>
        <el-tag v-if="server" class="tag" size="small" effect="plain">{{ server.transport }}</el-tag>
      </template>
      <template #extra>
        <div v-if="server" class="head-actions">
          <el-tag :type="server.status === 'ACTIVE' ? 'success' : 'info'" size="small">
            {{ server.status === 'ACTIVE' ? '启用中' : '已停用' }}
          </el-tag>
          <el-button :loading="probing" @click="probe">探活</el-button>
          <el-button v-if="canManage" type="primary" @click="importVisible = true">导入工具</el-button>
          <el-button v-if="canManage" @click="formVisible = true">编辑</el-button>
          <el-button :loading="loading" @click="load">刷新</el-button>
          <el-button v-if="canManage" type="danger" plain :loading="deleting" @click="remove">
            删除
          </el-button>
        </div>
      </template>
    </el-page-header>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="alert" />

    <el-result
      v-if="!loading && !server && error"
      :icon="statusCode === 403 ? 'warning' : 'error'"
      :title="statusCode === 403 ? '没有访问权限' : '接入点不存在'"
      :sub-title="statusCode === 403 ? '当前账号缺少 tool:read 权限。' : '请返回列表确认接入点是否已被删除。'"
    >
      <template #extra>
        <el-button @click="router.push('/tools')">返回工具管理</el-button>
      </template>
    </el-result>

    <template v-if="server">
      <el-card shadow="never" class="summary">
        <el-descriptions :column="3" size="small">
          <el-descriptions-item label="服务端地址" :span="2">
            <span class="mono">{{ server.url }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="超时">{{ server.timeout_s }} 秒</el-descriptions-item>
          <el-descriptions-item label="鉴权">
            {{ AUTH_LABELS[String(server.auth?.type ?? 'none')] ?? server.auth?.type ?? '无鉴权' }}
          </el-descriptions-item>
          <el-descriptions-item label="关联工具">{{ server.tool_count }}</el-descriptions-item>
          <el-descriptions-item label="登记时间">
            {{ formatTime(server.created_at) }}
          </el-descriptions-item>
          <el-descriptions-item label="最近探活" :span="2">
            <template v-if="server.latest_probe">
              <el-tag
                :type="server.latest_probe.verdict === 'OK' ? 'success' : 'danger'"
                size="small"
                effect="plain"
              >
                {{ server.latest_probe.verdict === 'OK' ? '连通' : server.latest_probe.verdict }}
              </el-tag>
              <span class="meta">
                远端 {{ server.latest_probe.tool_count }} 个工具 ·
                {{ server.latest_probe.latency_ms }}ms ·
                {{ formatTime(server.latest_probe.created_at) }}
              </span>
            </template>
            <span v-else class="muted">还没有探活记录</span>
          </el-descriptions-item>
          <el-descriptions-item label="描述" :span="3">
            <span v-if="server.description">{{ server.description }}</span>
            <span v-else class="muted">未填写</span>
          </el-descriptions-item>
        </el-descriptions>
      </el-card>

      <el-alert
        type="info"
        show-icon
        :closable="false"
        class="notice"
        title="接入点只是登记锚点，不是执行依赖"
      >
        <template #default>
          改这里的地址不会改动已导入工具的版本；已导入工具若要换地址，只能给它建新版本。
          停用或删除接入点都不影响已导入工具的执行。
        </template>
      </el-alert>

      <el-card shadow="never">
        <template #header>
          <div class="card-head">
            <span>由该接入点导入的工具（{{ tools.length }}）</span>
            <span v-if="unGranted" class="muted">{{ unGranted }} 个未授权</span>
          </div>
        </template>

        <el-table :data="tools" size="small" row-key="id">
          <el-table-column prop="code" label="编码" width="180" />
          <el-table-column prop="name" label="名称" min-width="140" show-overflow-tooltip />
          <el-table-column prop="remote_name" label="远端工具名" width="180" />
          <el-table-column label="风险" width="110">
            <template #default="{ row }">
              <el-tag v-if="row.risk_level" :type="riskType(row.risk_level)" size="small">
                {{ row.risk_level }}
              </el-tag>
              <span v-else class="muted">无版本</span>
            </template>
          </el-table-column>
          <el-table-column label="最新版本" width="90">
            <template #default="{ row }">
              {{ row.latest_version_no === null ? '—' : `v${row.latest_version_no}` }}
            </template>
          </el-table-column>
          <el-table-column label="授权" width="130">
            <template #default="{ row }">
              <el-tag :type="row.granted ? 'success' : 'info'" size="small">
                {{ row.granted ? '已授权' : '未授权' }}
              </el-tag>
              <el-button
                v-if="!row.granted && canManage"
                link
                type="primary"
                size="small"
                @click="router.push(`/tools/${row.id}`)"
              >
                去授权
              </el-button>
            </template>
          </el-table-column>
          <el-table-column label="来源" width="130">
            <template #default="{ row }">
              <el-tag v-if="row.url_drift" type="warning" size="small" effect="plain">
                地址已偏移
              </el-tag>
              <span v-else class="muted">一致</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="90" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="router.push(`/tools/${row.id}`)">
                工具详情
              </el-button>
            </template>
          </el-table-column>
        </el-table>

        <el-empty
          v-if="!tools.length"
          description="还没有从这个接入点导入工具。远端清单可用时，一次可导入一批。"
        >
          <el-button v-if="canManage" type="primary" @click="importVisible = true">导入工具</el-button>
        </el-empty>
      </el-card>

      <McpServerForm v-model:visible="formVisible" :server="server" @saved="onSaved" />
      <McpImportWizard
        v-model:visible="importVisible"
        :servers="server ? [server] : []"
        :server="server"
        @imported="onImported"
      />
    </template>
  </div>
</template>

<style scoped>
.breadcrumb {
  margin-bottom: 16px;
}

.title {
  font-size: 16px;
  font-weight: 600;
}

.tag {
  margin-left: 8px;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.alert {
  margin-bottom: 12px;
}

.summary {
  margin-bottom: 12px;
}

.notice {
  margin-bottom: 12px;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.meta {
  margin-left: 8px;
  font-size: 12px;
  color: #8a93a5;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}

.muted {
  font-size: 12px;
  color: #9aa3b5;
}
</style>
