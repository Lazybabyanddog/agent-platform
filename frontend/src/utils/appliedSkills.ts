/**
 * 执行记录中的 applied_skills 归一化：只展示 Skill 编码与版本号，不携带正文。
 */
export interface AppliedSkillLabel {
  skillCode: string
  versionNo: number | null
  label: string
}

export function appliedSkillLabels(items: unknown): AppliedSkillLabel[] {
  if (!Array.isArray(items)) return []
  const result: AppliedSkillLabel[] = []
  for (const item of items) {
    if (typeof item !== 'object' || item === null) continue
    const record = item as Record<string, unknown>
    const skillCode = typeof record.skill_code === 'string' ? record.skill_code : ''
    const versionNo = typeof record.version_no === 'number' ? record.version_no : null
    if (!skillCode && versionNo === null) continue
    result.push({
      skillCode,
      versionNo,
      label: versionNo === null ? skillCode : `${skillCode} v${versionNo}`,
    })
  }
  return result
}
