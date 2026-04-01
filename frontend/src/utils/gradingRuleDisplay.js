/**
 * 批改页列表标题：只用章节维度 section_type，不拼接 rule.name（避免出现括号补充说明）。
 */
export function ruleDisplayLabel(rule, sectionTypeKey) {
  const key = sectionTypeKey != null ? String(sectionTypeKey).trim() : ''
  if (!rule) return key
  return (rule.section_type || key).trim() || key
}
