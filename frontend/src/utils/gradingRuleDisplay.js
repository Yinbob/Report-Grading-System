/**
 * 批改页列表标题：只用章节维度 section_type，不拼接 rule.name（避免出现括号补充说明）。
 */
export function ruleDisplayLabel(rule, sectionTypeKey) {
  const key = sectionTypeKey != null ? String(sectionTypeKey).trim() : ''
  if (!rule) return key
  return (rule.section_type || key).trim() || key
}

/** 与后端 GradingRule.priority.desc() 一致：数值越大越靠前 */
export function sortGradingRulesByPriority(rules) {
  if (!Array.isArray(rules)) return []
  return [...rules].sort(
    (a, b) => (Number(b.priority) || 0) - (Number(a.priority) || 0)
  )
}

/** 旧数据或异常缺失某 section_type 时的 AI 区块占位（与后端 unmatched_section 语义一致） */
export function placeholderAiSectionForRule(maxScore) {
  const mx = Number(maxScore) > 0 ? Number(maxScore) : 10
  return {
    score_deduction: mx,
    reason: '（无 AI 条目）文档中可能未匹配到该章节，或本条为历史批改记录，请重新自动批改或人工评分。',
    suggestion: '请核对文档章节标题与评分规则中的章节类型是否一致。',
    grading_failed: false,
    details: [],
    unmatched_section: true,
  }
}

/**
 * 将 matched_sections + section_mapping 合并为按「标准章节（评分规则）」一行展示，
 * 避免多个文档小标题共用同一合并正文时重复多行。
 */
export function buildMatchedSectionsForDisplay(aiAnalysis, gradingRules = []) {
  const matched = aiAnalysis?.matched_sections
  if (!matched || typeof matched !== 'object') return []

  const mapping = aiAnalysis?.section_mapping
  if (!mapping || typeof mapping !== 'object' || Object.keys(mapping).length === 0) {
    return Object.keys(matched).map((name, index) => ({
      key: name,
      name,
      content: matched[name] ?? '',
      content_length: (matched[name] ?? '').length,
      index,
    }))
  }

  const byRule = {}
  for (const docTitle of Object.keys(mapping)) {
    const ruleType = mapping[docTitle]
    if (ruleType == null || ruleType === '') continue
    if (!byRule[ruleType]) byRule[ruleType] = { docs: [], content: '' }
    if (!byRule[ruleType].docs.includes(docTitle)) byRule[ruleType].docs.push(docTitle)
    const c = matched[docTitle]
    if (c && !byRule[ruleType].content) byRule[ruleType].content = c
  }
  for (const docTitle of Object.keys(matched)) {
    const ruleType = mapping[docTitle]
    if (!ruleType) continue
    const c = matched[docTitle] ?? ''
    if (byRule[ruleType] && !byRule[ruleType].content && c) byRule[ruleType].content = c
  }

  const ruleOrderFromDoc = Array.isArray(aiAnalysis.section_document_order)
    ? aiAnalysis.section_document_order
    : []
  const rulesPriority = sortGradingRulesByPriority(gradingRules).map((r) => r.section_type)
  const orderList =
    ruleOrderFromDoc.length > 0
      ? ruleOrderFromDoc
      : rulesPriority.length > 0
        ? rulesPriority
        : Object.keys(byRule)

  const seen = new Set()
  const rows = []
  const pushRule = (ruleType) => {
    if (seen.has(ruleType) || !byRule[ruleType]) return
    seen.add(ruleType)
    const g = byRule[ruleType]
    rows.push({
      key: ruleType,
      name: ruleType,
      content: g.content ?? '',
      content_length: (g.content ?? '').length,
    })
  }
  orderList.forEach(pushRule)
  Object.keys(byRule).forEach(pushRule)

  const mappedDocs = new Set(Object.keys(mapping))
  for (const docTitle of Object.keys(matched)) {
    if (mappedDocs.has(docTitle)) continue
    rows.push({
      key: `orphan:${docTitle}`,
      name: docTitle,
      content: matched[docTitle] ?? '',
      content_length: (matched[docTitle] ?? '').length,
    })
  }

  rows.forEach((r, i) => {
    r.index = i
  })
  return rows
}
