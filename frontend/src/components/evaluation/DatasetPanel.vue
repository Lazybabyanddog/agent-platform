<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import {
  createCase,
  createDataset,
  createDatasetVersion,
  getDatasetVersion,
  listCases,
  listDatasetVersions,
  listDatasets,
  updateCase,
  type Dataset,
  type DatasetCaseInput,
  type DatasetVersion,
  type DatasetVersionDetail,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

import { errorDetailLines, formatEvalError, formatTime } from './utils'

interface CaseDraftRow {
  rowKey: string
  caseId: string | null
  dirty: boolean
  key: string
  inputText: string
  expectedBehavior: string
  tagsText: string
  scenariosText: string
  partition: string
  status: string
}

const session = useSessionStore()
const canManage = computed(() => session.can('evaluation:dataset:manage'))

const datasets = ref<Dataset[]>([])
const selectedDatasetId = ref<string | null>(null)
const loadingDatasets = ref(false)
const rows = ref<CaseDraftRow[]>([])
const workingChangedSinceVersion = ref(false)
const versions = ref<DatasetVersion[]>([])
const loadingDetail = ref(false)

const versionError = ref<string[]>([])
const versionErrorTitle = ref('')
const saveError = ref<string[]>([])

const createDialogVisible = ref(false)
const createForm = ref({ code: '', name: '', description: '' })
const createSaving = ref(false)
const createErrors = ref<string[]>([])

const versionDrawerVisible = ref(false)
const versionDetailLoading = ref(false)
const versionDetail = ref<DatasetVersionDetail | null>(null)

const dirtyCount = computed(() => rows.value.filter((row) => row.dirty).length)
const selectedDataset = computed(
  () => datasets.value.find((item) => item.id === selectedDatasetId.value) ?? null,
)

function parseTags(text: string): string[] {
  return Array.from(
    new Set(
      text
        .split(/[,，\n]/)
        .map((part) => part.trim())
        .filter(Boolean),
    ),
  )
}

function draftFromCase(item: Awaited<ReturnType<typeof listCases>>[number]): CaseDraftRow {
  return {
    rowKey: item.id,
    caseId: item.id,
    dirty: false,
    key: item.key,
    inputText: JSON.stringify(item.input, null, 2),
    expectedBehavior: item.expected_behavior,
    tagsText: (item.tags ?? []).join(', '),
    scenariosText: (item.scenarios ?? []).join(', '),
    partition: item.partitions?.[0] ?? 'VALIDATION',
    status: item.status,
  }
}

function markDirty(row: CaseDraftRow): void {
  row.dirty = true
}

async function loadDatasets(keepSelection = true): Promise<void> {
  loadingDatasets.value = true
  try {
    datasets.value = await listDatasets()
    if (!keepSelection || !datasets.value.some((d) => d.id === selectedDatasetId.value)) {
      selectedDatasetId.value = datasets.value[0]?.id ?? null
      await loadDatasetDetail()
    }
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  } finally {
    loadingDatasets.value = false
  }
}

async function selectDataset(id: string): Promise<void> {
  if (id === selectedDatasetId.value) return
  if (dirtyCount.value > 0) {
    try {
      await ElMessageBox.confirm(
        `当前有 ${dirtyCount.value} 条未保存的本地编辑，切换数据集将丢失这些草稿。确认切换？`,
        '未保存修改提示',
        { type: 'warning', confirmButtonText: '放弃草稿并切换', cancelButtonText: '留下继续编辑' },
      )
    } catch {
      return
    }
  }
  selectedDatasetId.value = id
  await loadDatasetDetail()
}

async function loadDatasetDetail(): Promise<void> {
  const dsId = selectedDatasetId.value
  rows.value = []
  versions.value = []
  versionError.value = []
  saveError.value = []
  if (!dsId) return
  loadingDetail.value = true
  try {
    const [caseList, versionList] = await Promise.all([
      listCases(dsId),
      listDatasetVersions(dsId),
    ])
    if (selectedDatasetId.value !== dsId) return
    rows.value = caseList.map(draftFromCase)
    workingChangedSinceVersion.value = false
    versions.value = versionList
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  } finally {
    loadingDetail.value = false
  }
}

async function reloadWorkingDraft(): Promise<void> {
  if (dirtyCount.value > 0) {
    try {
      await ElMessageBox.confirm(
        `重新加载将覆盖 ${dirtyCount.value} 条未保存编辑，是否继续？`,
        '覆盖未保存编辑确认',
        { type: 'warning', confirmButtonText: '覆盖并重新加载', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  await loadDatasetDetail()
}

function addDraftRow(): void {
  workingChangedSinceVersion.value = true
  rows.value.unshift({
    rowKey: `draft-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    caseId: null,
    dirty: true,
    key: '',
    inputText: '{\n  "question": ""\n}',
    expectedBehavior: '',
    tagsText: '',
    scenariosText: '',
    partition: 'VALIDATION',
    status: 'PENDING',
  })
}

function toCasePayload(row: CaseDraftRow): DatasetCaseInput {
  let input: unknown
  try {
    input = JSON.parse(row.inputText)
  } catch {
    throw new Error(`用例「${row.key || '未命名'}」的输入不是合法 JSON，请修正后再保存`)
  }
  if (!input || typeof input !== 'object' || Array.isArray(input)) {
    throw new Error(`用例「${row.key || '未命名'}」的输入 JSON 必须是对象 {}`)
  }
  if (row.partition !== 'VALIDATION' && row.partition !== 'TUNING') {
    throw new Error(`用例「${row.key || '未命名'}」必须选择唯一分区：VALIDATION 或 TUNING`)
  }
  return {
    key: row.key.trim(),
    input: input as Record<string, unknown>,
    expected_behavior: row.expectedBehavior.trim(),
    tags: parseTags(row.tagsText),
    scenarios: parseTags(row.scenariosText),
    partitions: [row.partition],
  }
}

async function saveOneRow(row: CaseDraftRow): Promise<void> {
  const dsId = selectedDatasetId.value
  if (!dsId) return
  const payload = toCasePayload(row)
  const saved = row.caseId
    ? await updateCase(dsId, row.caseId, payload)
    : await createCase(dsId, payload)
  row.caseId = saved.id
  row.status = saved.status
  row.dirty = false
  workingChangedSinceVersion.value = true
}

async function saveRow(row: CaseDraftRow): Promise<void> {
  saveError.value = []
  try {
    await saveOneRow(row)
    ElMessage.success(`用例 ${row.key} 已保存`)
  } catch (error) {
    saveError.value = errorDetailLines(error)
    ElMessage.error(formatEvalError(error))
  }
}

async function saveAllDirty(): Promise<void> {
  saveError.value = []
  const dirtyRows = rows.value.filter((row) => row.dirty)
  for (const row of dirtyRows) {
    try {
      await saveOneRow(row)
    } catch (error) {
      // 出错即停：当前失败行与其余未保存行保持原草稿内容与 dirty 状态，绝不重载覆盖
      saveError.value = [
        `保存至用例「${row.key || '(未命名 key)'}」时中止，其余未保存修改已完整保留：`,
        ...errorDetailLines(error),
      ]
      return
    }
  }
  ElMessage.success(`已保存全部 ${dirtyRows.length} 条工作稿修改`)
}

async function generateVersion(): Promise<void> {
  const dsId = selectedDatasetId.value
  if (!dsId || !canManage.value) return
  versionError.value = []
  versionErrorTitle.value = ''
  try {
    const created = await createDatasetVersion(dsId)
    ElMessage.success(`已生成数据集版本 v${created.version_no}（用例 ${created.case_count} 个）`)
    versions.value = await listDatasetVersions(dsId)
    workingChangedSinceVersion.value = false
    // 仅刷新版本列表，绝不覆盖 rows 中的未保存编辑
  } catch (error) {
    // 生成版本失败：完整保留 rows 中全部未保存编辑，展示具体冲突定位与原因
    versionErrorTitle.value = formatEvalError(error)
    versionError.value = errorDetailLines(error).map((line) => {
      const match = line.match(/case_id=([0-9a-f-]{36})/)
      if (!match) return line
      const matched = rows.value.find((row) => row.caseId === match[1])
      return matched ? `冲突用例 key「${matched.key || '(空)'}」 → ${line}` : line
    })
  }
}

function openCreateDialog(): void {
  createForm.value = { code: '', name: '', description: '' }
  createErrors.value = []
  createDialogVisible.value = true
}

async function submitCreateDataset(): Promise<void> {
  createErrors.value = []
  createSaving.value = true
  try {
    const created = await createDataset({
      code: createForm.value.code.trim(),
      name: createForm.value.name.trim(),
      description: createForm.value.description.trim() || null,
    })
    createDialogVisible.value = false
    await loadDatasets(false)
    selectedDatasetId.value = created.id
    await loadDatasetDetail()
    ElMessage.success('数据集已创建')
  } catch (error) {
    createErrors.value = errorDetailLines(error)
  } finally {
    createSaving.value = false
  }
}

async function openVersionDetail(version: DatasetVersion): Promise<void> {
  const dsId = selectedDatasetId.value
  if (!dsId) return
  versionDrawerVisible.value = true
  versionDetailLoading.value = true
  versionDetail.value = null
  try {
    versionDetail.value = await getDatasetVersion(dsId, version.id)
  } catch (error) {
    ElMessage.error(formatEvalError(error))
    versionDrawerVisible.value = false
  } finally {
    versionDetailLoading.value = false
  }
}

onMounted(() => {
  if (!session.can('evaluation:read')) return
  void loadDatasets()
})
</script>

<template>
  <div class="dataset-panel">
    <el-row :gutter="16">
      <el-col :span="7">
        <div class="panel-toolbar">
          <strong>数据集列表</strong>
          <el-button v-if="canManage" size="small" type="primary" @click="openCreateDialog">
            新建数据集
          </el-button>
        </div>
        <el-table
          v-loading="loadingDatasets"
          :data="datasets"
          highlight-current-row
          size="small"
          border
          @row-click="(row: Dataset) => selectDataset(row.id)"
        >
          <el-table-column prop="code" label="编码" min-width="110" show-overflow-tooltip />
          <el-table-column prop="name" label="名称" min-width="120" show-overflow-tooltip />
          <el-table-column label="操作" width="70" align="center">
            <template #default="{ row }">
              <el-button
                link
                type="primary"
                size="small"
                :disabled="row.id === selectedDatasetId"
                @click.stop="selectDataset(row.id)"
              >
                {{ row.id === selectedDatasetId ? '当前' : '选择' }}
              </el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-empty v-if="!loadingDatasets && !datasets.length" description="暂无数据集" :image-size="60" />
      </el-col>

      <el-col :span="17">
        <template v-if="selectedDataset">
          <div class="panel-toolbar wrap">
            <div>
              <strong>{{ selectedDataset.name }}</strong>
              <el-tag size="small" class="ml8" type="info">{{ selectedDataset.code }}</el-tag>
              <el-tag v-if="dirtyCount || workingChangedSinceVersion" size="small" type="warning" class="ml8">
                当前内容存在未生成版本的改动
              </el-tag>
              <span v-if="dirtyCount" class="dirty-badge">其中未保存草稿 {{ dirtyCount }} 条</span>
            </div>
            <div class="toolbar-buttons">
              <el-button size="small" @click="reloadWorkingDraft">重新加载工作稿</el-button>
              <el-button
                v-if="canManage"
                size="small"
                @click="addDraftRow"
              >
                新增草稿用例
              </el-button>
              <el-button
                v-if="canManage"
                size="small"
                type="primary"
                plain
                :disabled="dirtyCount === 0"
                @click="saveAllDirty"
              >
                保存全部改动
              </el-button>
              <el-button
                v-if="canManage"
                size="small"
                type="success"
                @click="generateVersion"
              >
                生成版本
              </el-button>
            </div>
          </div>
          <div class="hint-text">
            生成版本读取服务端已保存工作稿；本地未保存草稿在生成版本失败（如分区冲突、无差异）时完整保留。
          </div>
          <el-alert
            v-if="!canManage"
            type="info"
            :closable="false"
            title="当前为只读视图（缺少 evaluation:dataset:manage），仅可查看用例与版本。"
            class="mb8"
          />
          <el-alert
            v-if="saveError.length"
            type="error"
            :closable="true"
            class="mb8"
            title="用例保存失败（未保存编辑已保留）"
            @close="saveError = []"
          >
            <ul class="error-list">
              <li v-for="(line, idx) in saveError" :key="idx">{{ line }}</li>
            </ul>
          </el-alert>
          <el-alert
            v-if="versionError.length"
            type="warning"
            :closable="true"
            class="mb8"
            :title="versionErrorTitle || '生成版本失败'"
            @close="versionError = []"
          >
            <ul class="error-list">
              <li v-for="(line, idx) in versionError" :key="idx">{{ line }}</li>
            </ul>
          </el-alert>

          <el-table v-loading="loadingDetail" :data="rows" size="small" border class="case-table">
            <el-table-column label="Key" width="130">
              <template #default="{ row }">
                <el-input
                  v-model="row.key"
                  size="small"
                  :disabled="!canManage || Boolean(row.caseId)"
                  placeholder="case key"
                  @input="markDirty(row)"
                />
              </template>
            </el-table-column>
            <el-table-column label="输入 JSON" min-width="220">
              <template #default="{ row }">
                <el-input
                  v-model="row.inputText"
                  type="textarea"
                  :autosize="{ minRows: 2, maxRows: 5 }"
                  size="small"
                  :disabled="!canManage"
                  @input="markDirty(row)"
                />
              </template>
            </el-table-column>
            <el-table-column label="期望行为" min-width="150">
              <template #default="{ row }">
                <el-input
                  v-model="row.expectedBehavior"
                  type="textarea"
                  :autosize="{ minRows: 2, maxRows: 4 }"
                  size="small"
                  :disabled="!canManage"
                  @input="markDirty(row)"
                />
              </template>
            </el-table-column>
            <el-table-column label="标签（逗号分隔）" width="130">
              <template #default="{ row }">
                <el-input
                  v-model="row.tagsText"
                  size="small"
                  :disabled="!canManage"
                  @input="markDirty(row)"
                />
              </template>
            </el-table-column>
            <el-table-column label="场景（逗号分隔）" width="130">
              <template #default="{ row }">
                <el-input
                  v-model="row.scenariosText"
                  size="small"
                  :disabled="!canManage"
                  @input="markDirty(row)"
                />
              </template>
            </el-table-column>
            <el-table-column label="分区" width="135">
              <template #default="{ row }">
                <el-select
                  v-model="row.partition"
                  size="small"
                  :disabled="!canManage"
                  @change="markDirty(row)"
                >
                  <el-option label="VALIDATION 验收" value="VALIDATION" />
                  <el-option label="TUNING 调参" value="TUNING" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="100" align="center">
              <template #default="{ row }">
                <el-tag v-if="row.dirty" size="small" type="warning">未保存</el-tag>
                <el-tag v-else size="small" :type="row.status === 'CONFIRMED' ? 'success' : 'info'">
                  {{ row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column v-if="canManage" label="操作" width="80" fixed="right">
              <template #default="{ row }">
                <el-button
                  link
                  type="primary"
                  size="small"
                  :disabled="!row.dirty"
                  @click="saveRow(row)"
                >
                  保存
                </el-button>
              </template>
            </el-table-column>
          </el-table>

          <el-divider content-position="left">已生成版本（{{ versions.length }}）</el-divider>
          <el-table :data="versions" size="small" border>
            <el-table-column prop="version_no" label="版本" width="70" />
            <el-table-column prop="case_count" label="总用例" width="80" />
            <el-table-column prop="validation_count" label="验收集" width="80" />
            <el-table-column prop="tuning_count" label="调参集" width="80" />
            <el-table-column prop="pending_count" label="待定项" width="80" />
            <el-table-column label="生成时间" min-width="170">
              <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="100">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="openVersionDetail(row)">
                  查看详情
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </template>
        <el-empty v-else description="请选择或新建一个数据集" />
      </el-col>
    </el-row>

    <el-dialog v-model="createDialogVisible" title="新建数据集" width="480px">
      <el-form label-width="90px">
        <el-form-item label="编码 code" required>
          <el-input v-model="createForm.code" placeholder="唯一编码，如 research-eval" />
        </el-form-item>
        <el-form-item label="名称" required>
          <el-input v-model="createForm.name" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="createForm.description" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <el-alert v-if="createErrors.length" type="error" :closable="false" class="mb8">
        <ul class="error-list">
          <li v-for="(line, idx) in createErrors" :key="idx">{{ line }}</li>
        </ul>
      </el-alert>
      <template #footer>
        <el-button @click="createDialogVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="createSaving"
          :disabled="!createForm.code.trim() || !createForm.name.trim()"
          @click="submitCreateDataset"
        >
          创建
        </el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="versionDrawerVisible" title="数据集版本详情" size="62%">
      <div v-loading="versionDetailLoading">
        <template v-if="versionDetail">
          <div class="version-summary">
            <el-tag type="primary">v{{ versionDetail.version.version_no }}</el-tag>
            <span>共 {{ versionDetail.version.case_count }} 条</span>
            <span>验收集 {{ versionDetail.version.validation_count }}</span>
            <span>调参集 {{ versionDetail.version.tuning_count }}</span>
            <span>hash: {{ versionDetail.version.content_hash.slice(0, 12) }}</span>
          </div>
          <el-table :data="versionDetail.cases" size="small" border>
            <el-table-column prop="key" label="Key" width="120" />
            <el-table-column label="分区" width="120">
              <template #default="{ row }">{{ row.partitions.join(', ') }}</template>
            </el-table-column>
            <el-table-column label="标签" width="140">
              <template #default="{ row }">{{ row.tags.join(', ') }}</template>
            </el-table-column>
            <el-table-column label="输入" min-width="200">
              <template #default="{ row }">
                <pre class="json-pre">{{ JSON.stringify(row.input) }}</pre>
              </template>
            </el-table-column>
            <el-table-column prop="expected_behavior" label="期望行为" min-width="160" />
          </el-table>
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.panel-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  gap: 8px;
}
.panel-toolbar.wrap {
  flex-wrap: wrap;
}
.toolbar-buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.ml8 {
  margin-left: 8px;
}
.mb8 {
  margin-bottom: 8px;
}
.dirty-badge {
  margin-left: 10px;
  color: #b88230;
  font-size: 12px;
}
.hint-text {
  font-size: 12px;
  color: #6b7280;
  margin-bottom: 8px;
}
.error-list {
  margin: 4px 0 0;
  padding-left: 18px;
  white-space: pre-wrap;
  word-break: break-word;
}
.json-pre {
  margin: 0;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
}
.version-summary {
  display: flex;
  gap: 12px;
  align-items: center;
  margin-bottom: 12px;
  font-size: 13px;
}
</style>
