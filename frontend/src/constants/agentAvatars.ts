import {
  Aim,
  ChatDotRound,
  Cpu,
  DataAnalysis,
  EditPen,
  Guide,
  Lightning,
  MagicStick,
  Opportunity,
  Promotion,
  Service,
  Tools,
} from '@element-plus/icons-vue'
import type { Component } from 'vue'

export const AGENT_AVATARS = [
  { key: 'spark', label: '灵感', icon: MagicStick, tone: '#7550b8', background: '#f0eafa' },
  { key: 'assistant', label: '助理', icon: Service, tone: '#235f93', background: '#e9f3fc' },
  { key: 'guide', label: '指南', icon: Guide, tone: '#156c6d', background: '#e5f5f3' },
  { key: 'compass', label: '探索', icon: Aim, tone: '#305aac', background: '#eaf0fd' },
  { key: 'insight', label: '洞察', icon: Opportunity, tone: '#98641b', background: '#fbf2df' },
  { key: 'support', label: '客服', icon: ChatDotRound, tone: '#aa4d28', background: '#fceee7' },
  { key: 'code', label: '代码', icon: Cpu, tone: '#475b76', background: '#edf2f7' },
  { key: 'tools', label: '工具', icon: Tools, tone: '#496440', background: '#edf5e8' },
  { key: 'data', label: '数据', icon: DataAnalysis, tone: '#156c77', background: '#e8f5f8' },
  { key: 'document', label: '文档', icon: EditPen, tone: '#7a4f8a', background: '#f5edf7' },
  { key: 'translate', label: '翻译', icon: Promotion, tone: '#3a6295', background: '#ecf4fb' },
  { key: 'idea', label: '创意', icon: Lightning, tone: '#9d5d16', background: '#fdf2df' },
] as const satisfies readonly {
  key: string
  label: string
  icon: Component
  tone: string
  background: string
}[]

export type AgentAvatarKey = (typeof AGENT_AVATARS)[number]['key']

export function agentAvatarOption(key: string | null | undefined) {
  return AGENT_AVATARS.find((option) => option.key === key) ?? null
}
