<script setup lang="ts">
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from 'element-plus'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { ApiError, describeError } from '@/api/client'
import {
  createTool,
  deleteMcpServer,
  deleteTool,
  listMcpServers,
  listTools,
  probeMcpServer,
  updateToolStatus,
  type McpServer,
  type RiskLevel,
  type Tool,
  type ToolType,
} from '@/api/endpoints'
import McpImportWizard from '@/components/tool/McpImportWizard.vue'
import McpServerForm from '@/components/tool/McpServerForm.vue'
import ToolSpecEditor from '@/components/tool/ToolSpecEditor.vue'
import { useSessionStore } from '@/stores/session'

const router = useRouter()
const session = useSessionStore()

const activeTab = ref<'tools' | 'servers'>('tools')

const tools = ref<Tool[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const keyword = ref('')
const togglingId = ref<string | null>(null)
const deletingId = ref<string | null>(null)

const dialogVisible = ref(false)
const creating = ref(false)
const createError = ref<string | null>(null)
const codeError = ref('')
const fieldErrors = ref<Record<string, string>>({})
const formRef = ref<FormInstance>()
const specEditor = ref<InstanceType<typeof ToolSpecEditor>>()

const servers = ref<McpServer[]>([])
const serversLoading = ref(false)
const serversError = ref<string | null>(null)
const serverKeyword = ref('')
const probingServerId = ref<string | null>(null)
const deletingServerId = ref<string | null>(null)
const serverFormVisible = ref(false)
const editingServer = ref<McpServer | null>(null)
const importVisible = ref(false)
const importServer = ref<McpServer | null>(null)

const RISK_LEVELS: RiskLevel[] = ['READ_ONLY', 'WRITE', 'HIGH']
const TYPE_OPTIONS: ToolType[] = ['HTTP', 'MCP']

/** 每种接入类型的契约骨架。切换类型时整体替换，避免把上一个类型的字段带过去。 */
const DEFAULT_SPECS: Record<ToolType, Record<string, unknown>> = {
  HTTP: {
    method: 'POST',
    url: 'https://',
    timeout_s: 15,
    headers: {},
    auth: { type: 'none' },
    input_schema: { type: 'object', properties: {} },
  },
  MCP: {
    transport: 'streamable_http',
    url: 'https://',
    tool_name: '',
    timeout_s: 15,
    headers: {},
    auth: { type: 'none' },
    input_schema: { type: 'object', properties: {} },
  },
}

function blankSpec(type: ToolType): Record<string, unknown> {
  return JSON.parse(JSON.stringify(DEFAULT_SPECS[type])) as Record<string, unknown>
}

const form = ref({
  code: '',
  name: '',
  description: '',
  type: 'HTTP' as ToolType,
  risk_level: 'READ_ONLY' as RiskLevel,
  spec: blankSpec('HTTP'),
})

const canManage = computed(() => session.can('tool:manage'))

const filtered = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return tools.value
  return tools.value.filter((tool) =>
    `${tool.code} ${tool.name}`.toLowerCase().includes(text),
  )
})

const filteredServers = computed(() => {
  const text = serverKeyword.value.trim().toLowerCase()
  if (!text) return servers.value
  return servers.value.filter((server) =>
    `${server.code} ${server.name} ${server.url}`.toLowerCase().includes(text),
  )
})

/**
 * 编码与名称只在点「创建」时校验：`trigger: []` 让 blur/change 事件不触发校验
 * （不写 trigger 反而会被每次 blur 触发），`formRef.validate()` 仍会覆盖这些规则。
 *
 * 探测远端工具发生在选定编码、名称之前，输入过程中的即时红字只会打断探测与试填。
 */
const rules: FormRules = {
  code: [
    { required: true, message: '请输入编码', trigger: [] },
    {
      pattern: /^[A-Za-z0-9_.-]{1,64}$/,
      message: '1~64 位，仅允许字母、数字与 _ . -',
      trigger: [],
    },
  ],
  name: [{ required: true, message: '请输入名称', trigger: [] }],
}

function riskType(risk: RiskLevel | null): 'success' | 'warning' | 'danger' | 'info' {
  if (risk === 'HIGH') return 'danger'
  if (risk === 'WRITE') return 'warning'
  if (risk === 'READ_ONLY') return 'success'
  return 'info'
}

function formatTime(value: string): string {
  return new Date(value).toLocaleString()
}

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    tools.value = await listTools()
  } catch (err) {
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

async function loadServers(): Promise<void> {
  serversLoading.value = true
  serversError.value = null
  try {
    servers.value = await listMcpServers()
  } catch (err) {
    serversError.value = describeError(err)
  } finally {
    serversLoading.value = false
  }
}

function openServerForm(server: McpServer | null = null): void {
  editingServer.value = server
  serverFormVisible.value = true
}

/** 登记/编辑只刷新列表：探活与导入都在详情页或向导里做 */
async function onServerSaved(): Promise<void> {
  await loadServers()
}

function openImport(server: McpServer | null = null): void {
  importServer.value = server
  importVisible.value = true
}

async function onImported(): Promise<void> {
  await Promise.all([loadServers(), load()])
}

async function probeServer(server: McpServer): Promise<void> {
  if (probingServerId.value) return
  probingServerId.value = server.id
  try {
    const result = await probeMcpServer(server.id)
    // 探活只追加记录：就地回填最近结论，不整表刷新
    server.latest_probe = {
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
    probingServerId.value = null
  }
}

async function removeServer(server: McpServer): Promise<void> {
  if (deletingServerId.value) return
  try {
    await ElMessageBox.confirm(
      `删除接入点「${server.code}」后：列表不再显示、编码可复用；探活记录与已导入的 ${server.tool_count} 个工具及其版本都保留，只是来源关联置空。确定删除？`,
      '删除接入点',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  deletingServerId.value = server.id
  try {
    await deleteMcpServer(server.id)
    ElMessage.success(`已删除接入点 ${server.code}`)
    await loadServers()
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) {
      ElMessage.warning('该接入点已被删除，列表将刷新')
      await loadServers()
      return
    }
    ElMessage.error(describeError(err))
  } finally {
    deletingServerId.value = null
  }
}

function verdictType(verdict: string): 'success' | 'danger' | 'info' {
  if (verdict === 'OK') return 'success'
  return 'danger'
}

async function toggleStatus(row: Tool, value: boolean): Promise<void> {
  const target = value ? 'ACTIVE' : 'DISABLED'
  if (row.status === target) return
  togglingId.value = row.id
  try {
    const updated = await updateToolStatus(row.id, { status: target })
    Object.assign(row, updated)
    ElMessage.success(`${row.code} 已${target === 'ACTIVE' ? '启用' : '停用'}`)
  } catch (err) {
    error.value = describeError(err)
    await load()
  } finally {
    togglingId.value = null
  }
}

function openCreate(): void {
  form.value = {
    code: '',
    name: '',
    description: '',
    type: 'HTTP',
    risk_level: 'READ_ONLY',
    spec: blankSpec('HTTP'),
  }
  codeError.value = ''
  createError.value = null
  fieldErrors.value = {}
  dialogVisible.value = true
}

function switchType(value: ToolType): void {
  // 后端对 MCP 契约是 {**spec} 合并，会原样保留未知键：
  // 若把带 method 的 HTTP 骨架交给 MCP，脏字段会静默进入不可变版本，之后删不掉
  form.value.spec = blankSpec(value)
  fieldErrors.value = {}
}

/** 选中远端工具后，用它的描述补工具级描述；不覆盖用户已写的内容。 */
function onRemoteTool(tool: { name: string; description: string | null }): void {
  if (!tool.description) return
  if (form.value.description.trim()) return
  form.value.description = tool.description
}

async function submit(): Promise<void> {
  if (!formRef.value || !specEditor.value) return
  codeError.value = ''
  createError.value = null
  fieldErrors.value = {}

  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return

  const specErrors = specEditor.value.validate()
  if (Object.keys(specErrors).length) {
    fieldErrors.value = specErrors
    createError.value = '调用契约还有未修正的问题'
    return
  }

  creating.value = true
  try {
    const created = await createTool({
      code: form.value.code.trim(),
      name: form.value.name.trim(),
      description: form.value.description.trim() || null,
      type: form.value.type,
      risk_level: form.value.risk_level,
      spec: specEditor.value.getSpec(),
    })
    dialogVisible.value = false
    ElMessage.success(`已创建工具 ${created.code}`)
    await router.push(`/tools/${created.id}`)
  } catch (err) {
    if (err instanceof ApiError) {
      if (err.code === 'CONFLICT') {
        codeError.value = '该编码在本租户已存在，请换一个'
        return
      }
      if (err.code === 'VALIDATION_FAILED') {
        const codeDetail = err.details.find((detail) => detail.field === 'code')
        if (codeDetail) {
          codeError.value = codeDetail.reason ?? '编码不合法'
          return
        }
        fieldErrors.value = Object.fromEntries(
          err.details
            .filter((detail) => detail.field)
            .map((detail) => [detail.field as string, detail.reason ?? '不合法']),
        )
        if (Object.keys(fieldErrors.value).length) {
          createError.value = '调用契约校验未通过'
          return
        }
      }
    }
    createError.value = describeError(err)
  } finally {
    creating.value = false
  }
}

async function remove(tool: Tool): Promise<void> {
  if (deletingId.value) return
  try {
    await ElMessageBox.confirm(
      `删除「${tool.code}」后：列表不再显示、编码可复用、不可恢复；历史调用记录与审计事件仍保留。确定删除？`,
      '删除工具',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  deletingId.value = tool.id
  try {
    await deleteTool(tool.id)
    ElMessage.success(`已删除工具 ${tool.code}`)
    await load()
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) {
      ElMessage.warning('该工具已被删除，列表将刷新')
      await load()
      return
    }
    ElMessage.error(describeError(err))
  } finally {
    deletingId.value = null
  }
}

onMounted(() => {
  void load()
  void loadServers()
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2 class="page-title">工具管理</h2>
        <p class="page-hint">注册 HTTP / MCP 工具契约、维护版本、授权并验证调用。</p>
      </div>
      <div class="actions">
        <el-input
          v-if="activeTab === 'tools'"
          v-model="keyword"
          placeholder="按编码 / 名称过滤"
          clearable
          class="search"
        />
        <el-input
          v-else
          v-model="serverKeyword"
          placeholder="按编码 / 名称 / 地址过滤"
          clearable
          class="search"
        />
        <el-button
          :loading="activeTab === 'tools' ? loading : serversLoading"
          @click="activeTab === 'tools' ? load() : loadServers()"
        >
          刷新
        </el-button>
        <el-button v-if="canManage && activeTab === 'tools'" type="primary" @click="openCreate">
          新建工具
        </el-button>
        <el-button
          v-if="canManage && activeTab === 'servers'"
          type="primary"
          @click="openServerForm()"
        >
          登记接入点
        </el-button>
      </div>
    </div>

    <el-tabs v-model="activeTab" class="tabs">
      <el-tab-pane label="工具" name="tools">
        <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="alert">
          <template #default>
            <el-button size="small" @click="load">重试</el-button>
          </template>
        </el-alert>

    <el-table v-loading="loading" :data="filtered" stripe row-key="id">
      <el-table-column prop="code" label="编码" width="180" />
      <el-table-column prop="name" label="名称" min-width="150" />
      <el-table-column prop="description" label="描述" min-width="180" show-overflow-tooltip />
      <el-table-column label="类型" width="80">
        <template #default="{ row }">
          <el-tag size="small" effect="plain">{{ row.type }}</el-tag>
        </template>
      </el-table-column>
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
      <el-table-column label="状态" width="120">
        <template #default="{ row }">
          <el-switch
            v-if="canManage"
            :model-value="row.status === 'ACTIVE'"
            :disabled="togglingId === row.id"
            :loading="togglingId === row.id"
            inline-prompt
            active-text="启用"
            inactive-text="停用"
            @change="(value: boolean) => toggleStatus(row, value)"
          />
          <el-tag v-else :type="row.status === 'ACTIVE' ? 'success' : 'info'" size="small">
            {{ row.status === 'ACTIVE' ? '启用中' : '已停用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="更新时间" width="180">
        <template #default="{ row }">{{ formatTime(row.updated_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="160" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="router.push(`/tools/${row.id}`)">详情</el-button>
          <el-button
            v-if="canManage"
            link
            type="danger"
            :loading="deletingId === row.id"
            :disabled="deletingId !== null && deletingId !== row.id"
            @click="remove(row)"
          >
            删除
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-empty
      v-if="!loading && !filtered.length"
      :description="tools.length ? '没有匹配的工具。' : '还没有注册任何工具。'"
    >
      <el-button v-if="canManage && !tools.length" type="primary" @click="openCreate">
        新建工具
      </el-button>
    </el-empty>
      </el-tab-pane>

      <el-tab-pane label="接入点" name="servers">
        <p class="page-hint tab-hint">
          一个服务端登记一次，再从它批量导入工具。接入点只是登记锚点：改地址不会改动已导入工具的版本，
          删掉它也不会影响已导入工具的执行。
        </p>

        <el-alert
          v-if="serversError"
          :title="serversError"
          type="error"
          show-icon
          :closable="false"
          class="alert"
        >
          <template #default>
            <el-button size="small" @click="loadServers">重试</el-button>
          </template>
        </el-alert>

        <el-table v-loading="serversLoading" :data="filteredServers" stripe row-key="id">
          <el-table-column prop="code" label="编码" width="160" />
          <el-table-column prop="name" label="名称" min-width="140" />
          <el-table-column prop="url" label="服务端地址" min-width="240" show-overflow-tooltip />
          <el-table-column label="最近探活" width="190">
            <template #default="{ row }">
              <template v-if="row.latest_probe">
                <el-tag
                  :type="verdictType(row.latest_probe.verdict)"
                  size="small"
                  effect="plain"
                >
                  {{ row.latest_probe.verdict === 'OK' ? '连通' : row.latest_probe.verdict }}
                </el-tag>
                <span class="probe-meta">
                  {{ row.latest_probe.tool_count }} 个工具 · {{ formatTime(row.latest_probe.created_at) }}
                </span>
              </template>
              <span v-else class="muted">未探活</span>
            </template>
          </el-table-column>
          <el-table-column label="关联工具" width="90">
            <template #default="{ row }">{{ row.tool_count }}</template>
          </el-table-column>
          <el-table-column label="操作" width="230" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="router.push(`/mcp-servers/${row.id}`)">
                详情
              </el-button>
              <el-button
                link
                type="primary"
                :loading="probingServerId === row.id"
                :disabled="probingServerId !== null && probingServerId !== row.id"
                @click="probeServer(row)"
              >
                探活
              </el-button>
              <el-button v-if="canManage" link type="primary" @click="openImport(row)">
                导入工具
              </el-button>
              <el-button
                v-if="canManage"
                link
                type="danger"
                :loading="deletingServerId === row.id"
                :disabled="deletingServerId !== null && deletingServerId !== row.id"
                @click="removeServer(row)"
              >
                删除
              </el-button>
            </template>
          </el-table-column>
        </el-table>

        <el-empty
          v-if="!serversLoading && !filteredServers.length"
          :description="servers.length ? '没有匹配的接入点。' : '还没有登记任何接入点。'"
        >
          <el-button v-if="canManage && !servers.length" type="primary" @click="openServerForm()">
            登记接入点
          </el-button>
        </el-empty>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="dialogVisible" title="新建工具" width="820px" top="6vh">
      <el-alert
        v-if="createError"
        :title="createError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-form ref="formRef" :model="form" :rules="rules" label-width="72px">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="编码" prop="code" :error="codeError || undefined">
              <el-input
                v-model="form.code"
                placeholder="如 order_lookup"
                maxlength="64"
                @input="codeError = ''"
              />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="名称" prop="name">
              <el-input v-model="form.name" placeholder="如 订单查询" maxlength="160" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="描述" prop="description">
          <el-input
            v-model="form.description"
            type="textarea"
            :autosize="{ minRows: 2, maxRows: 3 }"
            placeholder="可选"
          />
        </el-form-item>
        <el-form-item label="接入类型" prop="type">
          <el-radio-group v-model="form.type" @change="switchType">
            <el-radio-button v-for="item in TYPE_OPTIONS" :key="item" :value="item">
              {{ item }}
            </el-radio-button>
          </el-radio-group>
          <span class="risk-hint">
            MCP 走远程 streamable_http，平台不托管本地进程（不支持 stdio）
          </span>
        </el-form-item>
        <el-form-item label="风险等级" prop="risk_level">
          <el-select v-model="form.risk_level" class="risk-select">
            <el-option v-for="level in RISK_LEVELS" :key="level" :label="level" :value="level" />
          </el-select>
          <span class="risk-hint">HIGH 风险工具在测试调用时需显式确认</span>
        </el-form-item>
      </el-form>

      <el-divider content-position="left">调用契约（将作为 v1 保存）</el-divider>
      <ToolSpecEditor
        ref="specEditor"
        v-model="form.spec"
        :type="form.type"
        :errors="fieldErrors"
        @remote-tool="onRemoteTool"
      />

      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submit">创建</el-button>
      </template>
    </el-dialog>

    <McpServerForm
      v-model:visible="serverFormVisible"
      :server="editingServer"
      @saved="onServerSaved"
    />
    <McpImportWizard
      v-model:visible="importVisible"
      :servers="servers"
      :server="importServer"
      @imported="onImported"
    />
  </div>
</template>

<style scoped>
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}

.page-head .page-title {
  margin: 0;
}

.page-hint {
  margin: 4px 0 0;
  font-size: 12px;
  color: #8a93a5;
}

.actions {
  display: flex;
  gap: 8px;
}

.search {
  width: 240px;
}

.dialog-error {
  margin-bottom: 12px;
}

.alert {
  margin-bottom: 12px;
}

.risk-select {
  width: 160px;
  margin-right: 12px;
}

.risk-hint {
  font-size: 12px;
  color: #8a93a5;
}

.muted {
  font-size: 12px;
  color: #9aa3b5;
}

.tabs {
  margin-top: 4px;
}

.tab-hint {
  margin: 0 0 12px;
}

.probe-meta {
  margin-left: 6px;
  font-size: 12px;
  color: #8a93a5;
}
</style>
