<script setup lang="ts">
import { ElMessage, type FormRules } from 'element-plus'
import { computed, ref, watch } from 'vue'

import { ApiError, describeError } from '@/api/client'
import {
  createMcpServer,
  listSecrets,
  probeMcpTool,
  updateMcpServer,
  type McpProbeTool,
  type McpServer,
  type McpServerCreateInput,
  type Secret,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

const props = withDefaults(
  defineProps<{
    visible: boolean
    /** 传入时为编辑：改的是登记锚点，不会改动已导入工具的版本 */
    server?: McpServer | null
  }>(),
  { server: null },
)

const emit = defineEmits<{
  'update:visible': [boolean]
  saved: [McpServer]
}>()

const session = useSessionStore()

const AUTH_TYPES = [
  { value: 'none', label: '无鉴权' },
  { value: 'bearer', label: 'Bearer Token' },
  { value: 'header', label: '自定义 Header' },
]
const UUID_PATTERN = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/
const CODE_PATTERN = /^[A-Za-z0-9_.-]{1,64}$/
const VERDICT_LABELS: Record<string, string> = {
  OK: '连通',
  MCP_PROBE_AUTH_FAILED: '认证失败',
  MCP_PROBE_TIMEOUT: '请求超时',
  MCP_PROBE_UNREACHABLE: '无法连接',
  MCP_PROBE_PROTOCOL_ERROR: '远端未按 MCP 协议响应',
}

const isEdit = computed(() => props.server !== null)

const form = ref({
  code: '',
  name: '',
  description: '',
  transport: 'streamable_http',
  url: 'https://',
  timeout_s: 15,
  authType: 'none',
  secretRefId: '',
  headerName: '',
  headersText: '{}',
})

const errors = ref<Record<string, string>>({})
const codeError = ref('')
const submitError = ref('')
const saving = ref(false)

const probing = ref(false)
const probeError = ref('')
const probeVerdict = ref<string | null>(null)
const probeToolCount = ref(0)
const probeTools = ref<McpProbeTool[]>([])

const secretOptions = ref<Secret[]>([])
const secretLoading = ref(false)
const secretLoadError = ref('')
const canManageSecrets = computed(() => session.can('secret:manage'))

/** 编码与名称只在提交时校验，避免编辑过程中不断弹红字 */
const rules: FormRules = {
  code: [{ required: true, message: '请输入编码', trigger: [] }],
  name: [{ required: true, message: '请输入名称', trigger: [] }],
}

watch(
  () => props.visible,
  (visible) => {
    if (!visible) return
    const server = props.server
    form.value = {
      code: server?.code ?? '',
      name: server?.name ?? '',
      description: server?.description ?? '',
      transport: server?.transport ?? 'streamable_http',
      url: server?.url ?? 'https://',
      timeout_s: server?.timeout_s ?? 15,
      authType: (server?.auth?.type as string) ?? 'none',
      secretRefId: (server?.auth?.secret_ref_id as string) ?? '',
      headerName: (server?.auth?.name as string) ?? '',
      headersText: JSON.stringify(server?.headers ?? {}, null, 2),
    }
    errors.value = {}
    codeError.value = ''
    submitError.value = ''
    probeError.value = ''
    probeVerdict.value = null
    probeTools.value = []
    if (form.value.authType !== 'none') void loadSecrets()
  },
)

watch(
  () => form.value.authType,
  (value) => {
    if (value !== 'none') void loadSecrets()
  },
)

async function loadSecrets(): Promise<void> {
  if (!canManageSecrets.value || secretOptions.value.length) return
  secretLoading.value = true
  secretLoadError.value = ''
  try {
    const page = await listSecrets()
    secretOptions.value = page.items
  } catch (err) {
    secretLoadError.value = describeError(err)
  } finally {
    secretLoading.value = false
  }
}

function buildHeaders(): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(form.value.headersText || '{}')
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
    return parsed as Record<string, unknown>
  } catch {
    return null
  }
}

function buildAuth(): Record<string, unknown> {
  const auth: Record<string, unknown> = { type: form.value.authType }
  if (form.value.authType !== 'none') auth.secret_ref_id = form.value.secretRefId.trim()
  if (form.value.authType === 'header') auth.name = form.value.headerName.trim()
  return auth
}

/** 本地校验与后端同序：先端点，再编码；一次把所有问题摆出来，不逐条试错 */
function validate(): boolean {
  const next: Record<string, string> = {}
  const url = form.value.url.trim()
  if (!url.startsWith('http://') && !url.startsWith('https://')) {
    next.url = '需为绝对 http(s) 地址'
  }
  const timeout = Number(form.value.timeout_s)
  if (!Number.isFinite(timeout) || timeout <= 0 || timeout > 300) {
    next.timeout_s = '需在 (0, 300] 之间'
  }
  if (!buildHeaders()) {
    next.headers = '请求头需为 JSON 对象'
  }
  if (form.value.authType !== 'none') {
    if (!UUID_PATTERN.test(form.value.secretRefId.trim())) {
      next['auth.secret_ref_id'] = '请选择或填写 Secret 的 UUID'
    }
    if (form.value.authType === 'header' && !form.value.headerName.trim()) {
      next['auth.name'] = '请填写 Header 名称'
    }
  }
  if (!CODE_PATTERN.test(form.value.code.trim())) {
    next.code = '1~64 位，仅允许字母、数字与 _ . -'
  }
  if (!form.value.name.trim()) next.name = '请输入名称'

  errors.value = next
  return Object.keys(next).length === 0
}

async function probe(): Promise<void> {
  probeError.value = ''
  probeVerdict.value = null
  probeTools.value = []
  const url = form.value.url.trim()
  if (!url.startsWith('http')) {
    probeError.value = '请先填写绝对 http(s) 地址'
    return
  }
  const headers = buildHeaders()
  if (!headers) {
    probeError.value = '请求头不是合法 JSON，请先修正'
    return
  }

  probing.value = true
  try {
    const result = await probeMcpTool({
      transport: 'streamable_http',
      url,
      auth: buildAuth(),
      headers,
      timeout_s: Number(form.value.timeout_s),
    })
    probeVerdict.value = result.verdict
    probeToolCount.value = result.tools.length
    probeTools.value = result.tools
    if (result.verdict !== 'OK') {
      probeError.value = result.error_summary ?? '探活未通过'
    }
  } catch (err) {
    probeError.value = describeError(err)
  } finally {
    probing.value = false
  }
}

async function submit(): Promise<void> {
  submitError.value = ''
  codeError.value = ''
  if (!validate()) return

  const payload: McpServerCreateInput = {
    code: form.value.code.trim(),
    name: form.value.name.trim(),
    description: form.value.description.trim() || null,
    transport: 'streamable_http',
    url: form.value.url.trim(),
    auth: buildAuth(),
    headers: buildHeaders() ?? {},
    timeout_s: Number(form.value.timeout_s),
  }

  saving.value = true
  try {
    const saved = props.server
      ? await updateMcpServer(props.server.id, payload)
      : await createMcpServer(payload)
    ElMessage.success(isEdit.value ? `已更新接入点 ${saved.code}` : `已登记接入点 ${saved.code}`)
    emit('saved', saved)
    emit('update:visible', false)
  } catch (err) {
    if (err instanceof ApiError) {
      if (err.code === 'CONFLICT') {
        codeError.value = '该编码已被占用，请换一个'
        return
      }
      if (err.code === 'VALIDATION_FAILED') {
        // 接入点接口的字段名不带 spec. 前缀，可直接落到表单项上
        const mapped = Object.fromEntries(
          err.details
            .filter((detail) => detail.field)
            .map((detail) => [detail.field as string, detail.reason ?? '不合法']),
        )
        if (Object.keys(mapped).length) {
          errors.value = { ...errors.value, ...mapped }
          submitError.value = '还有字段未通过校验'
          return
        }
      }
    }
    submitError.value = describeError(err)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <el-dialog
    :model-value="visible"
    :title="isEdit ? '编辑接入点' : '登记接入点'"
    width="720px"
    top="8vh"
    @update:model-value="emit('update:visible', $event)"
  >
    <el-alert
      v-if="submitError"
      :title="submitError"
      type="error"
      show-icon
      :closable="false"
      class="block"
    />

    <el-form :model="form" :rules="rules" label-width="88px">
      <el-row :gutter="12">
        <el-col :span="12">
          <el-form-item label="编码" prop="code" :error="codeError || errors.code || undefined">
            <el-input
              v-model="form.code"
              placeholder="如 knowledge_mcp"
              maxlength="64"
              @input="codeError = ''"
            />
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="名称" prop="name" :error="errors.name || undefined">
            <el-input v-model="form.name" placeholder="如 知识库 MCP" maxlength="160" />
          </el-form-item>
        </el-col>
      </el-row>

      <el-form-item label="描述">
        <el-input
          v-model="form.description"
          type="textarea"
          :autosize="{ minRows: 2, maxRows: 3 }"
          placeholder="可选：这个服务端提供哪些工具、由谁维护"
        />
      </el-form-item>

      <el-form-item label="传输方式">
        <el-select v-model="form.transport" disabled class="narrow">
          <el-option value="streamable_http" label="streamable_http（远程 HTTP）" />
        </el-select>
        <span class="hint">平台不托管本地进程，stdio 不成立</span>
      </el-form-item>

      <el-form-item label="服务端地址" :error="errors.url || undefined">
        <el-input v-model="form.url" placeholder="https://knowledge.example.com/mcp" />
      </el-form-item>

      <el-row :gutter="12">
        <el-col :span="12">
          <el-form-item label="鉴权">
            <el-select v-model="form.authType" class="narrow">
              <el-option
                v-for="item in AUTH_TYPES"
                :key="item.value"
                :label="item.label"
                :value="item.value"
              />
            </el-select>
          </el-form-item>
        </el-col>
        <el-col :span="12">
          <el-form-item label="超时（秒）" :error="errors.timeout_s || undefined">
            <el-input-number v-model="form.timeout_s" :min="1" :max="300" :step="1" />
          </el-form-item>
        </el-col>
      </el-row>

      <el-form-item
        v-if="form.authType !== 'none'"
        label="Secret"
        :error="errors['auth.secret_ref_id'] || undefined"
      >
        <el-select
          v-model="form.secretRefId"
          filterable
          allow-create
          default-first-option
          :loading="secretLoading"
          placeholder="选择凭据，或直接粘贴 Secret 的 UUID"
          class="wide"
        >
          <el-option
            v-for="item in secretOptions"
            :key="item.id"
            :label="`${item.name}（${item.code}）`"
            :value="item.id"
          />
        </el-select>
        <div v-if="!canManageSecrets" class="hint">
          没有凭据管理权限，只能填写已有 Secret 的 UUID
        </div>
        <div v-if="secretLoadError" class="hint error">{{ secretLoadError }}</div>
      </el-form-item>

      <el-form-item
        v-if="form.authType === 'header'"
        label="Header 名"
        :error="errors['auth.name'] || undefined"
      >
        <el-input v-model="form.headerName" placeholder="如 X-API-Key" class="narrow" />
      </el-form-item>

      <el-form-item label="请求头" :error="errors.headers || undefined">
        <el-input v-model="form.headersText" type="textarea" :autosize="{ minRows: 2, maxRows: 4 }" />
        <div class="hint">JSON 对象，如 {"X-Tenant": "demo"}</div>
      </el-form-item>
    </el-form>

    <el-divider content-position="left">先探活</el-divider>
    <div class="probe-row">
      <el-button :loading="probing" @click="probe">用当前表单值探活</el-button>
      <el-tag v-if="probeVerdict === 'OK'" type="success" size="small">
        连通 · 远端 {{ probeToolCount }} 个工具
      </el-tag>
      <el-tag v-else-if="probeVerdict" type="danger" size="small">
        {{ VERDICT_LABELS[probeVerdict] ?? probeVerdict }}
      </el-tag>
      <span v-if="probeTools.length" class="hint">
        {{ probeTools.map((tool) => tool.name).join('、') }}
      </span>
      <span v-if="probeError" class="hint error">{{ probeError }}</span>
    </div>

    <template #footer>
      <el-button @click="emit('update:visible', false)">取消</el-button>
      <el-button type="primary" :loading="saving" @click="submit">
        {{ isEdit ? '保存' : '登记' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.block {
  margin-bottom: 12px;
}

.narrow {
  width: 220px;
}

.wide {
  width: 100%;
}

.hint {
  font-size: 12px;
  color: #8a93a5;
  line-height: 1.6;
}

.error {
  color: #f56c6c;
}

.probe-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
</style>
