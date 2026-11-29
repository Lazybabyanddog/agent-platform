<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { describeError } from '@/api/client'
import {
  importMcpTools,
  listMcpServerTools,
  probeMcpTool,
  type McpImportItem,
  type McpProbeTool,
  type McpServer,
  type RiskLevel,
} from '@/api/endpoints'

type Row = {
  name: string
  description: string | null
  /** 该远端名已从本接入点导入过：默认跳过，避免重复码整批失败 */
  imported: boolean
  selected: boolean
  code: string
}

const props = withDefaults(
  defineProps<{
    visible: boolean
    servers: McpServer[]
    /** 从详情页打开时预选接入点 */
    server?: McpServer | null
  }>(),
  { server: null },
)

const emit = defineEmits<{
  'update:visible': [boolean]
  imported: [McpServer]
}>()

const router = useRouter()

const RISK_LEVELS: RiskLevel[] = ['READ_ONLY', 'WRITE', 'HIGH']
const CODE_PATTERN = /^[A-Za-z0-9_.-]{1,64}$/
const MAX_BATCH = 50

const serverId = ref('')
const prefix = ref('')
const riskLevel = ref<RiskLevel>('READ_ONLY')
const rows = ref<Row[]>([])
const probing = ref(false)
const probed = ref(false)
const probeError = ref('')
const importing = ref(false)
const submitError = ref('')
const results = ref<McpImportItem[] | null>(null)

const current = computed(() => props.servers.find((item) => item.id === serverId.value) ?? null)
const selectedRows = computed(() => rows.value.filter((row) => row.selected && !row.imported))
const overLimit = computed(() => selectedRows.value.length > MAX_BATCH)
const createdIds = computed(
  () => new Set((results.value ?? []).filter((item) => item.tool_id).map((item) => item.tool_id)),
)
const summary = computed(() => {
  const items = results.value ?? []
  return {
    created: items.filter((item) => item.status === 'created').length,
    skipped: items.filter((item) => item.status === 'skipped').length,
    failed: items.filter((item) => item.status === 'failed').length,
  }
})

function sanitize(raw: string): string {
  const cleaned = raw.replace(/[^A-Za-z0-9_.-]/g, '_').replace(/^_+|_+$/g, '')
  return cleaned || 'tool'
}

function makeCode(name: string): string {
  return `${prefix.value}${sanitize(name)}`.slice(0, 64)
}

watch(
  () => props.visible,
  (visible) => {
    if (!visible) return
    results.value = null
    rows.value = []
    probed.value = false
    probeError.value = ''
    submitError.value = ''
    riskLevel.value = 'READ_ONLY'
    // 先清空再赋值：重新打开时即使预选接入点没变，也要重新探活
    const target = props.server?.id ?? props.servers[0]?.id ?? ''
    serverId.value = ''
    serverId.value = target
  },
)

watch(serverId, (value) => {
  results.value = null
  probed.value = false
  probeError.value = ''
  rows.value = []
  if (!value) return
  prefix.value = `mcp_${sanitize(current.value?.code ?? 'server')}_`
  void loadRows()
})

watch(prefix, () => {
  for (const row of rows.value) row.code = makeCode(row.name)
})

/**
 * 探活拉清单 + 已导入集合：
 * 远端清单用接入点自己的连接配置去取（与导入时服务端现取的是同一份来源），
 * 已导入集合来自 `GET /mcp-servers/{id}/tools`，用于默认跳过重复项。
 */
async function loadRows(): Promise<void> {
  const server = current.value
  if (!server) return
  probing.value = true
  probeError.value = ''
  try {
    const [probe, imported] = await Promise.all([
      probeMcpTool({
        transport: server.transport || 'streamable_http',
        url: server.url,
        auth: server.auth,
        headers: server.headers,
        timeout_s: server.timeout_s,
      }),
      listMcpServerTools(server.id),
    ])
    const importedNames = new Set(
      imported.map((item) => item.remote_name).filter((name): name is string => !!name),
    )
    rows.value = (probe.verdict === 'OK' ? probe.tools : []).map((tool: McpProbeTool) => ({
      name: tool.name,
      description: tool.description ?? null,
      imported: importedNames.has(tool.name),
      selected: !importedNames.has(tool.name),
      code: makeCode(tool.name),
    }))
    probed.value = true
    if (probe.verdict !== 'OK') {
      probeError.value = probe.error_summary ?? '探活未通过，远端清单不可用'
    }
  } catch (err) {
    probeError.value = describeError(err)
  } finally {
    probing.value = false
  }
}

function toggle(row: Row): void {
  if (row.imported) return
  row.selected = !row.selected
}

function validate(): boolean {
  if (!selectedRows.value.length) {
    submitError.value = '请至少勾选一个工具'
    return false
  }
  if (overLimit.value) {
    submitError.value = `单批最多 ${MAX_BATCH} 个，请减少勾选`
    return false
  }
  const seen = new Set<string>()
  for (const row of selectedRows.value) {
    if (!CODE_PATTERN.test(row.code)) {
      submitError.value = `${row.name} 的编码不合法：1~64 位字母、数字与 _ . -`
      return false
    }
    if (seen.has(row.code)) {
      submitError.value = `编码 ${row.code} 在本批重复`
      return false
    }
    seen.add(row.code)
  }
  return true
}

async function submit(): Promise<void> {
  submitError.value = ''
  const server = current.value
  if (!server || !validate()) return

  importing.value = true
  try {
    results.value = await importMcpTools(server.id, {
      tools: selectedRows.value.map((row) => ({ remote_name: row.name, code: row.code })),
      risk_level: riskLevel.value,
    })
    const created = results.value.filter((item) => item.status === 'created').length
    ElMessage.success(`已导入 ${created} 个工具，记得逐个授权`)
    emit('imported', server)
  } catch (err) {
    submitError.value = describeError(err)
  } finally {
    importing.value = false
  }
}

function statusType(status: string): 'success' | 'info' | 'danger' {
  if (status === 'created') return 'success'
  if (status === 'skipped') return 'info'
  return 'danger'
}

function goGrant(toolId: string | null | undefined): void {
  if (!toolId) return
  emit('update:visible', false)
  void router.push(`/tools/${toolId}`)
}

function close(): void {
  emit('update:visible', false)
}
</script>

<template>
  <el-dialog
    :model-value="visible"
    :title="results ? '导入结果' : '从接入点导入工具'"
    width="880px"
    top="6vh"
    @update:model-value="emit('update:visible', $event)"
  >
    <template v-if="!results">
      <el-alert
        v-if="submitError"
        :title="submitError"
        type="error"
        show-icon
        :closable="false"
        class="block"
      />

      <el-form label-width="88px">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="接入点">
              <el-select v-model="serverId" filterable class="wide">
                <el-option
                  v-for="item in servers"
                  :key="item.id"
                  :label="`${item.name}（${item.code}）`"
                  :value="item.id"
                />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="风险等级">
              <el-select v-model="riskLevel" class="narrow">
                <el-option v-for="level in RISK_LEVELS" :key="level" :label="level" :value="level" />
              </el-select>
              <span class="hint">整批共用</span>
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="编码前缀">
          <el-input v-model="prefix" class="narrow" maxlength="20" />
          <span class="hint">与远端工具名拼接成落库编码，可逐行改</span>
        </el-form-item>
      </el-form>

      <el-alert
        v-if="probeError"
        :title="probeError"
        type="warning"
        show-icon
        :closable="false"
        class="block"
      >
        <template #default>
          <el-button size="small" :loading="probing" @click="loadRows">重新探活</el-button>
        </template>
      </el-alert>

      <div class="toolbar">
        <span class="hint">
          已勾选 {{ selectedRows.length }} 个
          <template v-if="current">（单批上限 {{ MAX_BATCH }}；接入点现有 {{ current.tool_count }} 个已导入工具）</template>
        </span>
        <el-button size="small" :loading="probing" @click="loadRows">重新探活</el-button>
      </div>

      <el-table v-loading="probing" :data="rows" size="small" row-key="name" max-height="360">
        <el-table-column width="46">
          <template #default="{ row }">
            <el-checkbox
              :model-value="row.selected"
              :disabled="row.imported"
              @change="toggle(row)"
            />
          </template>
        </el-table-column>
        <el-table-column prop="name" label="远端工具名" width="180" />
        <el-table-column prop="description" label="描述" min-width="160" show-overflow-tooltip />
        <el-table-column label="落库编码" width="240">
          <template #default="{ row }">
            <el-input
              v-model="row.code"
              size="small"
              maxlength="64"
              :disabled="row.imported || !row.selected"
            />
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.imported" type="info" size="small">已导入</el-tag>
            <span v-else-if="!probed" class="hint">—</span>
            <el-tag v-else type="success" size="small" effect="plain">可导入</el-tag>
          </template>
        </el-table-column>
      </el-table>

      <el-empty v-if="!probing && !rows.length" description="远端没有可导入的工具，先确认探活是否通过。" />
    </template>

    <template v-else>
      <el-alert
        :title="`导入完成：${summary.created} 创建 / ${summary.skipped} 跳过 / ${summary.failed} 失败`"
        type="info"
        show-icon
        :closable="false"
        class="block"
      >
        <template #default>
          导入产生的工具尚未授权：未授权的工具不能被 Agent 版本绑定，也不能试调用。
        </template>
      </el-alert>

      <el-table :data="results" size="small" max-height="420">
        <el-table-column prop="remote_name" label="远端工具名" width="180" />
        <el-table-column prop="code" label="编码" width="200" />
        <el-table-column label="结果" width="100">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="说明 / 授权" min-width="240">
          <template #default="{ row }">
            <template v-if="row.status === 'created'">
              <el-tag type="info" size="small" effect="plain" class="gap">未授权</el-tag>
              <el-button
                v-if="createdIds.has(row.tool_id)"
                link
                type="primary"
                size="small"
                @click="goGrant(row.tool_id)"
              >
                去授权
              </el-button>
            </template>
            <span v-else class="hint">{{ row.reason }}</span>
          </template>
        </el-table-column>
      </el-table>
    </template>

    <template #footer>
      <template v-if="!results">
        <el-button @click="close">取消</el-button>
        <el-button
          type="primary"
          :loading="importing"
          :disabled="!probed || !selectedRows.length || overLimit"
          @click="submit"
        >
          导入 {{ selectedRows.length }} 个工具
        </el-button>
      </template>
      <template v-else>
        <el-button @click="close">关闭</el-button>
        <el-button type="primary" @click="router.push('/tools')">查看工具列表</el-button>
      </template>
    </template>
  </el-dialog>
</template>

<style scoped>
.block {
  margin-bottom: 12px;
}

.wide {
  width: 100%;
}

.narrow {
  width: 200px;
  margin-right: 12px;
}

.hint {
  font-size: 12px;
  color: #8a93a5;
  line-height: 1.6;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.gap {
  margin-right: 8px;
}
</style>
