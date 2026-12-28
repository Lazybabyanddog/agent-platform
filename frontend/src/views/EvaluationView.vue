<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import DatasetPanel from '@/components/evaluation/DatasetPanel.vue'
import ReportPanel from '@/components/evaluation/ReportPanel.vue'
import RunPanel from '@/components/evaluation/RunPanel.vue'
import ScorerPanel from '@/components/evaluation/ScorerPanel.vue'
import { useSessionStore } from '@/stores/session'

const TABS = ['datasets', 'scorers', 'runs', 'reports'] as const
type EvalTab = (typeof TABS)[number]

const route = useRoute()
const router = useRouter()
const session = useSessionStore()

const canRead = computed(() => session.can('evaluation:read'))

const activeTab = computed<EvalTab>({
  get() {
    const raw = typeof route.query.tab === 'string' ? route.query.tab : ''
    return (TABS as readonly string[]).includes(raw) ? (raw as EvalTab) : 'datasets'
  },
  set(tab) {
    const query: Record<string, string | null | (string | null)[]> = {
      ...route.query,
      tab,
    }
    if (tab !== 'reports') delete query.run_id
    void router.replace({ query })
  },
})

function handleViewReport(runId: string): void {
  void router.push({ query: { tab: 'reports', run_id: runId } })
}
</script>

<template>
  <div class="evaluation-view">
    <el-alert
      v-if="!canRead"
      type="warning"
      title="当前账号没有评估中心访问权限（需要 evaluation:read）"
      :closable="false"
      show-icon
    />
    <el-card v-else shadow="never">
      <el-tabs v-model="activeTab" class="eval-tabs">
        <el-tab-pane label="数据集" name="datasets" lazy>
          <DatasetPanel />
        </el-tab-pane>
        <el-tab-pane label="评分器" name="scorers" lazy>
          <ScorerPanel />
        </el-tab-pane>
        <el-tab-pane label="评估运行" name="runs" lazy>
          <RunPanel @view-report="handleViewReport" />
        </el-tab-pane>
        <el-tab-pane label="报告对比" name="reports" lazy>
          <ReportPanel />
        </el-tab-pane>
      </el-tabs>
    </el-card>
  </div>
</template>

<style scoped>
.evaluation-view {
  padding: 4px;
}
</style>
