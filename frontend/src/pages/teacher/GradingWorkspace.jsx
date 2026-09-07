import React, { useState, useEffect, useRef, useMemo } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Card, Row, Col, Form, InputNumber, Input, Button, Collapse, message, Space, Tag, Descriptions, Modal, Alert, Affix, Tabs } from 'antd'
import { ArrowLeftOutlined, CheckOutlined, CloseOutlined, EditOutlined, ReloadOutlined, FileTextOutlined } from '@ant-design/icons'
import api, { getErrorMessage } from '../../services/api'
import { downloadBlob } from '../../utils/blobDownload'
import PageHeader from '../../components/PageHeader'
import {
  ruleDisplayLabel,
  sortGradingRulesByPriority,
  placeholderAiSectionForRule,
  buildMatchedSectionsForDisplay,
} from '../../utils/gradingRuleDisplay'

import { WorkspaceSkeleton } from '../../components/PageSkeleton'

const { Panel } = Collapse
const { TextArea } = Input

/** 教师评语输入框初始值：优先 teacher_comment；若仅有 AI 建议则留空 */
function initialTeacherCommentField(scoreInfo) {
  if (!scoreInfo || typeof scoreInfo !== 'object') return ''
  if (scoreInfo.teacher_comment != null && String(scoreInfo.teacher_comment).trim() !== '') {
    return scoreInfo.teacher_comment
  }
  if (scoreInfo.ai_suggestion != null && String(scoreInfo.ai_suggestion).trim() !== '') return ''
  return ''
}

/** 只读展示的 AI 改进建议（兼容旧数据仅含 comment） */
function aiSuggestionForDisplay(scoreInfo) {
  if (!scoreInfo || typeof scoreInfo !== 'object') return ''
  if (scoreInfo.ai_suggestion) return scoreInfo.ai_suggestion
  return scoreInfo.comment || ''
}

function sumWeightedScoresFromRules(values, rules) {
  if (!rules || !rules.length) return 0
  let total = 0
  rules.forEach(rule => {
    const st = rule.section_type
    const score = parseFloat(values[`score_${st}`]) || 0
    total += score
  })
  return total
}

function isAbortError(error) {
  if (!error) return false
  if (error.code === 'ERR_CANCELED') return true
  if (error.name === 'CanceledError') return true
  if (error.name === 'AbortError') return true
  return false
}

/** ISO 时间字符串比较：newIso 是否严格晚于 baseIso（用于轮询检测新一轮批改已落库） */
function isIsoStrictlyAfter(newIso, baseIso) {
  if (!newIso || !baseIso) return false
  const a = Date.parse(newIso)
  const b = Date.parse(baseIso)
  if (Number.isNaN(a) || Number.isNaN(b)) return false
  return a > b
}

/** 教师文档 /grading/teacher-documents/:id/result 响应指纹（不依赖服务端是否返回 result_updated_at） */
function teacherGradingResultFingerprint(payload) {
  const gr = payload?.grading_result
  const ru = payload?.result_updated_at ?? ''
  if (!gr || typeof gr !== 'object') return `nor|${ru}`
  let aiStr = ''
  try {
    aiStr = JSON.stringify(gr.ai_analysis ?? {})
  } catch (_) {
    aiStr = ''
  }
  const sug = String(gr.improvement_suggestions ?? '').slice(0, 300)
  return [ru, String(gr.total_score ?? ''), String(aiStr.length), aiStr.slice(0, 1200), sug].join('|')
}

/** 批量批改行 GET 指纹 */
function batchGradingRowFingerprint(row) {
  if (!row || typeof row !== 'object') return ''
  const u = row.updated_at ?? row.created_at ?? ''
  const ai = row.ai_analysis_json ?? ''
  return [u, String(row.total_score ?? ''), String(ai.length), ai.slice(0, 1200)].join('|')
}

function cacheBustParams() {
  return { _: Date.now() }
}

/**
 * 「AI批改结果」折叠标题上的得分：仅来自本轮 AI（detailed_scores / 扣分），不读取教师表单。
 */
function computeAiPanelSectionScore(maxScore, gradingFailed, dsRow, deduction) {
  if (gradingFailed) {
    return maxScore
  }
  if (dsRow != null && typeof dsRow.score === 'number' && !Number.isNaN(Number(dsRow.score))) {
    return Math.max(0, Math.min(maxScore, Number(dsRow.score)))
  }
  const ded = Math.min(Number(deduction) || 0, maxScore)
  return Math.max(0, maxScore - ded)
}

function AISectionPanelHeader({ sectionName, maxScore, gradingFailed, unmatchedSection, aiScore }) {
  const score = Math.max(0, Math.min(Number(aiScore) || 0, maxScore))
  const showFailedTag = !!gradingFailed
  const tagColor = showFailedTag
    ? 'red'
    : score >= maxScore * 0.8
      ? 'green'
      : score >= maxScore * 0.6
        ? 'orange'
        : 'red'
  const dispDeduction = maxScore - score
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
      <span>{sectionName}</span>
      <Space>
        <Tag color={tagColor}>
          得分: {score.toFixed(1)} / {maxScore}
        </Tag>
        {unmatchedSection && <Tag color="default">未匹配文档章节</Tag>}
        {showFailedTag && <Tag color="red">AI评分失败·请人工复核</Tag>}
        <span style={{ color: 'var(--color-text-tertiary)', fontSize: '12px' }}>
          扣{dispDeduction.toFixed(1)}分
        </span>
      </Space>
    </div>
  )
}

const GradingWorkspace = () => {
  const { documentId, batchResultId } = useParams()
  const navigate = useNavigate()
  const [document, setDocument] = useState(null) // 教师文档
  const [batchResult, setBatchResult] = useState(null) // 批量批改结果
  const [aiResult, setAiResult] = useState(null)
  const [loading, setLoading] = useState(true)
  const [form] = Form.useForm()
  const [previewHtml, setPreviewHtml] = useState('')
  const [metadata, setMetadata] = useState(null)
  const [metadataModalVisible, setMetadataModalVisible] = useState(false)
  const [metadataForm] = Form.useForm()
  const [metadataLoading, setMetadataLoading] = useState(false)
  const [sections, setSections] = useState([])
  const [gradingStatus, setGradingStatus] = useState(null) // 'idle', 'grading', 'completed'
  const pollTimerRef = useRef(null)
  const [gradingCompletedShown, setGradingCompletedShown] = useState(false) // 防止重复显示批改完成消息
  const [gradingRules, setGradingRules] = useState([]) // 动态评分规则
  const [totalScore, setTotalScore] = useState(0) // 各章得分之和
  const [manualScoresCache, setManualScoresCache] = useState({}) // 用于展示 AI 建议与字段拆分
  const isDocumentMode = !!documentId // 是否为文档模式
  const isBatchResultMode = !!batchResultId // 是否为批量批改结果模式
  const loadRequestIdRef = useRef(0)

  useEffect(() => {
    if (!documentId && !batchResultId) {
      navigate('/teacher/grading', { replace: true })
      return
    }
    const ac = new AbortController()
    const { signal } = ac
    const reqId = ++loadRequestIdRef.current
    if (isBatchResultMode) {
      void loadBatchResultData(signal, reqId)
    } else if (isDocumentMode) {
      void loadDocumentData(signal, reqId)
    }

    return () => {
      ac.abort()
      if (pollTimerRef.current) {
        clearInterval(pollTimerRef.current)
        pollTimerRef.current = null
      }
    }
  }, [documentId, batchResultId])

  const clearPollTimer = () => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current)
      pollTimerRef.current = null
    }
  }
  
  const loadGradingRules = async (signal) => {
    try {
      const response = await api.get('/grading-rules', {
        params: { is_active: true },
        signal,
      })
      setGradingRules(Array.isArray(response.data) ? response.data : [])
      return response.data || []
    } catch (error) {
      if (isAbortError(error)) {
        throw error
      }
      console.error('加载评分规则失败:', error)
      setGradingRules([])
      return []
    }
  }

  const loadBatchResultData = async (signal, reqId) => {
    const rid = reqId != null ? reqId : ++loadRequestIdRef.current
    try {
      setLoading(true)
      // 加载批量批改结果
      const resultRes = await api.get(`/grading/batch-results/${batchResultId}`, { signal })
      if (rid !== loadRequestIdRef.current) return
      setBatchResult(resultRes.data)
      
      const rulesLoaded = await loadGradingRules(signal)
      if (rid !== loadRequestIdRef.current) return

      // 解析AI分析结果
      let aiAnalysis = null
      if (resultRes.data.ai_analysis_json) {
        try {
          aiAnalysis = JSON.parse(resultRes.data.ai_analysis_json)
        } catch (e) {
          console.error('解析AI分析结果失败:', e)
        }
      }
      if (rid !== loadRequestIdRef.current) return

      // 设置AI结果
      if (aiAnalysis) {
        setAiResult({
          grading_result: {
            total_score: resultRes.data.total_score || 0,
            detailed_scores: aiAnalysis.detailed_scores || {},
            improvement_suggestions: resultRes.data.improvement_suggestions || ''
          },
          ai_analysis: aiAnalysis
        })
      }
      
      // 解析手动评分结果
      const initialValues = {}
      if (resultRes.data.manual_scores_json) {
        try {
          const manualScores = JSON.parse(resultRes.data.manual_scores_json)
          setManualScoresCache(manualScores)
          Object.keys(manualScores).forEach(sectionType => {
            const scoreData = manualScores[sectionType]
            initialValues[`score_${sectionType}`] = scoreData.score || 0
            initialValues[`comment_${sectionType}`] = initialTeacherCommentField(scoreData)
          })
        } catch (e) {
          console.error('解析手动评分结果失败:', e)
        }
      } else if (aiAnalysis && aiAnalysis.sections) {
        const prevForm = form.getFieldsValue()
        const rules = Array.isArray(rulesLoaded) ? rulesLoaded : []
        const detailed = aiAnalysis.detailed_scores || {}
        setManualScoresCache(detailed)
        rules.forEach((rule) => {
          const sectionType = rule.section_type
          const ds = detailed[sectionType] || {}
          const prevScore = prevForm[`score_${sectionType}`]
          if (prevScore !== undefined && prevScore !== null && prevScore !== '') {
            initialValues[`score_${sectionType}`] = Number(prevScore)
          } else {
            initialValues[`score_${sectionType}`] = undefined
          }
          const prevC = String(prevForm[`comment_${sectionType}`] ?? '').trim()
          initialValues[`comment_${sectionType}`] =
            prevC || initialTeacherCommentField(ds) || ''
        })
      }
      
      // 无 manual_scores_json 时，总体评语跟本轮 AI 改进建议；有 manual 时仍优先用接口里的改进建议刷新总评展示
      initialValues.overall_comment =
        resultRes.data.improvement_suggestions ||
        resultRes.data.overall_comment ||
        ''

      // 延迟设置表单值，确保Form组件已渲染
      setTimeout(() => {
        if (rid !== loadRequestIdRef.current) return
        if (!resultRes.data.manual_scores_json) {
          form.resetFields()
        }
        form.setFieldsValue(initialValues)

        const rules = Array.isArray(rulesLoaded) ? rulesLoaded : []
        if (rules.length > 0) {
          setTotalScore(sumWeightedScoresFromRules(initialValues, rules))
        }
      }, 100)
      
      // 加载章节信息 - 使用批改结果中的matched_sections（大模型智能匹配的章节）
      try {
        const gradingResult = resultRes.data
        if (gradingResult.ai_analysis_json) {
          const aiAnalysis = JSON.parse(gradingResult.ai_analysis_json)
          if (aiAnalysis.matched_sections) {
            const matchedSections = buildMatchedSectionsForDisplay(aiAnalysis, rulesLoaded)
            if (rid !== loadRequestIdRef.current) return
            setSections(matchedSections)
          } else {
            // 降级到原始sections API
            const sectionsRes = await api.get(`/document/batch-results/${batchResultId}/sections`, {
              signal,
            })
            if (rid !== loadRequestIdRef.current) return
            if (sectionsRes.data && sectionsRes.data.sections) {
              setSections(sectionsRes.data.sections)
            }
          }
        } else {
          // 如果没有ai_analysis_json，降级到原始sections API
          const sectionsRes = await api.get(`/document/batch-results/${batchResultId}/sections`, {
            signal,
          })
          if (rid !== loadRequestIdRef.current) return
          if (sectionsRes.data && sectionsRes.data.sections) {
            setSections(sectionsRes.data.sections)
          }
        }
      } catch (error) {
        if (isAbortError(error)) return
        console.error('加载章节信息失败:', error)
        // 章节加载失败时不影响其他功能
      }

      // 加载文档预览
      try {
        const previewRes = await api.get(`/document/batch-results/${batchResultId}/preview`, {
          signal,
          responseType: 'text',
          transformResponse: (r) => r,
        })
        if (rid !== loadRequestIdRef.current) return
        setPreviewHtml(previewRes.data || '')
      } catch (error) {
        if (isAbortError(error)) return
        console.error('加载文档预览失败:', error)
        // 预览加载失败时不影响其他功能
      }
    } catch (error) {
      if (isAbortError(error)) return
      console.error('加载批量批改结果失败:', error)
      if (error.response?.status === 404) {
        message.error('批改结果不存在')
        navigate('/teacher/grading')
      } else {
        message.error('加载失败：' + getErrorMessage(error))
      }
    } finally {
      if (rid === loadRequestIdRef.current) {
        setLoading(false)
      }
    }
  }

  const loadDocumentData = async (signal, reqId) => {
    const rid = reqId != null ? reqId : ++loadRequestIdRef.current
    try {
      setLoading(true)
      // 加载文档信息
      const docRes = await api.get(`/files/teacher/${documentId}`, { signal })
      if (rid !== loadRequestIdRef.current) return
      setDocument(docRes.data)
      
      const rulesLoaded = await loadGradingRules(signal)
      if (rid !== loadRequestIdRef.current) return
      
      // 加载批改结果
      try {
        const resultRes = await api.get(`/grading/teacher-documents/${documentId}/result`, {
          signal,
          params: cacheBustParams(),
        })
        if (rid !== loadRequestIdRef.current) return
        if (resultRes.data.grading_result) {
          setAiResult({ 
            grading_result: resultRes.data.grading_result,
            ai_analysis: resultRes.data.grading_result.ai_analysis || { sections: {} }
          })
          const gradingResult = resultRes.data.grading_result
          const prevForm = form.getFieldsValue()
          const rules = Array.isArray(rulesLoaded) && rulesLoaded.length
            ? rulesLoaded
            : (gradingRules || [])
          const scores = gradingResult.detailed_scores || gradingResult.manual_scores || {}
          // 下方「AI 改进建议」等展示用：始终跟本轮 AI 的 detailed_scores
          setManualScoresCache(gradingResult.detailed_scores || {})

          const initialValues = {}
          const persistedBySection = (gradingResult.manual_scores && typeof gradingResult.manual_scores === 'object')
            ? gradingResult.manual_scores
            : {}

          const fillSection = (sectionType) => {
            const scoreInfo = scores[sectionType] || {}
            const prevScore = prevForm[`score_${sectionType}`]
            const persisted = persistedBySection[sectionType]
            // 分数：不用 AI 自动填；优先保留当前表单，其次已保存的教师 manual_scores
            if (persisted != null && typeof persisted === 'object' && persisted.score != null && persisted.score !== '') {
              initialValues[`score_${sectionType}`] = Number(persisted.score)
            } else if (prevScore !== undefined && prevScore !== null && prevScore !== '') {
              initialValues[`score_${sectionType}`] = Number(prevScore)
            } else {
              initialValues[`score_${sectionType}`] = undefined
            }
            const prevC = String(prevForm[`comment_${sectionType}`] ?? '').trim()
            // 教师评语：保留已输入；无则仅用后端里的教师评语字段，不把 AI suggestion 塞进输入框
            initialValues[`comment_${sectionType}`] =
              prevC || initialTeacherCommentField(scoreInfo) || ''
          }

          if (rules.length > 0) {
            rules.forEach((rule) => fillSection(rule.section_type))
          } else {
            Object.keys(scores).forEach((sectionType) => fillSection(sectionType))
          }

          // 总体评语：随每次重新批改的 AI 总评更新
          initialValues.overall_comment = gradingResult.improvement_suggestions || ''

          form.resetFields()
          form.setFieldsValue(initialValues)

          const total = sumWeightedScoresFromRules(initialValues, rulesLoaded || gradingRules || [])
          setTotalScore(total)
        }
      } catch (error) {
        if (isAbortError(error)) return
        // 批改结果可能不存在，忽略错误
        console.log('未找到批改结果')
      }
      
      // 加载预览
      try {
        const previewRes = await api.get(`/document/teacher/${documentId}/preview`, {
          signal,
          responseType: 'text',
          transformResponse: (r) => r,
        })
        if (rid !== loadRequestIdRef.current) return
        setPreviewHtml(previewRes.data || '')
      } catch (error) {
        if (isAbortError(error)) return
        console.error('加载预览失败:', error)
      }
      
      // 设置元数据
      if (rid !== loadRequestIdRef.current) return
      if (docRes.data.metadata_json) {
        try {
          const metadata = JSON.parse(docRes.data.metadata_json)
          setMetadata(metadata)
        } catch (e) {
          console.error('解析元数据失败:', e)
        }
      }
      
      // 加载章节信息（包含完整内容）
      try {
        const sectionsRes = await api.get(`/document/teacher/${documentId}/sections`, { signal })
        if (rid !== loadRequestIdRef.current) return
        setSections(sectionsRes.data.sections || [])
      } catch (error) {
        if (isAbortError(error)) return
        console.error('加载章节失败:', error)
      }
    } catch (error) {
      if (isAbortError(error)) return
      console.error('加载文档数据失败:', error)
      message.error('加载文档失败: ' + getErrorMessage(error))
    } finally {
      if (rid === loadRequestIdRef.current) {
        setLoading(false)
      }
    }
  }
  
  const handleEditMetadata = () => {
    // 根据模式设置表单初始值
    if (isBatchResultMode && batchResult) {
      metadataForm.setFieldsValue({
        filename: batchResult.filename || '',
        student_id: batchResult.student_id || '',
        student_name: batchResult.student_name || '',
        course_name: batchResult.course_name || '',
      })
    } else if (isDocumentMode && document) {
      let docMeta = {}
      try {
        docMeta = document.metadata_json ? (typeof document.metadata_json === 'string' ? JSON.parse(document.metadata_json) : document.metadata_json) : {}
      } catch (e) {
        console.warn('解析文档 metadata 失败', e)
      }
      metadataForm.setFieldsValue({
        filename: document.filename || '',
        student_id: document.student_id || docMeta.student_id || '',
        student_name: document.student_name || document.author || docMeta.student_name || '',
        course_name: document.course_name || docMeta.course_name || '',
        assignment_title: docMeta.assignment_title || '',
        document_title: document.title || docMeta.document_title || '',
      })
    }
    setMetadataModalVisible(true)
  }
  
  const handleMetadataSubmit = async () => {
    try {
      const values = await metadataForm.validateFields()
      setMetadataLoading(true)
      
      if (isBatchResultMode) {
        const payload = {
          student_name: values.student_name ?? '',
          student_id: values.student_id ?? '',
          course_name: values.course_name ?? '',
        }
        const fn = (values.filename ?? '').trim()
        if (fn) payload.filename = fn
        await api.put(`/grading/batch-results/${batchResultId}/metadata`, payload)
        message.success('元数据更新成功')
        setMetadataModalVisible(false)
        await loadBatchResultData()
      } else if (isDocumentMode) {
        // 教师文档模式：调用 files 的 teacher 更新接口
        // 映射：student_name/student_id/course_name -> 表字段；document_title -> title；assignment_title -> metadata_json
        const docPayload = {
          student_name: values.student_name ?? '',
          student_id: values.student_id ?? '',
          course_name: values.course_name ?? '',
          title: values.document_title ?? document?.title ?? '',  // 同步到 document.title，保证展示一致
          custom_fields: {
            assignment_title: values.assignment_title ?? '',
            document_title: values.document_title ?? '',
          },
        }
        const fnDoc = (values.filename ?? '').trim()
        if (fnDoc) docPayload.filename = fnDoc
        await api.put(`/files/teacher/${documentId}`, docPayload)
        message.success('元数据更新成功')
        setMetadataModalVisible(false)
        await loadDocumentData()
      }
    } catch (error) {
      message.error('更新失败：' + getErrorMessage(error))
    } finally {
      setMetadataLoading(false)
    }
  }

  const handleSubmit = async (values) => {
    try {
      // 构建动态评分结果
      const scores = {}
      
      // 根据规则动态构建评分数据
      gradingRules.forEach(rule => {
        const sectionType = rule.section_type
        const scoreKey = `score_${sectionType}`
        const commentKey = `comment_${sectionType}`
        
        if (values[scoreKey] !== undefined) {
          scores[sectionType] = {
            score: parseFloat(values[scoreKey]) || 0,
            max_score: rule.max_score || 10.0,
            comment: values[commentKey] || '',
            teacher_comment: values[commentKey] || '',
            rule_id: rule.id,
            weight: 1.0
          }
        }
      })
      
      // 如果没有规则，提示用户配置规则
      if (Object.keys(scores).length === 0) {
        message.warning('没有找到评分规则，请先在规则配置页面创建规则')
        return
      }
      
      if (isBatchResultMode) {
        // 批量批改结果模式：保存到BatchGradingResult
        await api.post(`/grading/batch-results/${batchResultId}/manual-grade`, {
          scores,
          overall_comment: values.overall_comment || ''
        })
        message.success('批改完成')
        // 重新加载数据以显示最新结果
        await loadBatchResultData()
      } else if (isDocumentMode) {
        // 文档模式：保存批改结果到文档metadata（总分与后端一致：各章得分相加）
        const totalScore = gradingRules.reduce((sum, rule) => {
          const st = rule.section_type
          const s = scores[st]
          if (!s) return sum
          return sum + (parseFloat(s.score) || 0)
        }, 0)
        const gradingResult = {
          total_score: totalScore,
          detailed_scores: scores,
          improvement_suggestions: values.overall_comment || '',
          manual_scores: scores
        }
        
        // 更新文档metadata
        const docRes = await api.get(`/files/teacher/${documentId}`)
        const metadata = docRes.data.metadata_json ? JSON.parse(docRes.data.metadata_json) : {}
        metadata.grading_result = gradingResult
        
        await api.put(`/files/teacher/${documentId}`, {
          custom_fields: { grading_result: gradingResult }
        })
        message.success('批改完成')
        // 重新加载数据以显示最新结果
        await loadDocumentData()
      }
    } catch (error) {
      message.error('提交失败：' + getErrorMessage(error))
    }
  }

  const handleAutoGrade = async () => {
    try {
      // 重置完成标志，允许显示新的批改完成消息
      setGradingCompletedShown(false)
      clearPollTimer()

      if (isDocumentMode) {
        if (!documentId) {
          message.error('文档ID不存在')
          return
        }
        let baselineResultUpdatedAt = null
        let baselineFingerprint = ''
        try {
          const baselineRes = await api.get(`/grading/teacher-documents/${documentId}/result`, {
            params: cacheBustParams(),
          })
          baselineResultUpdatedAt = baselineRes.data.result_updated_at ?? null
          baselineFingerprint = teacherGradingResultFingerprint(baselineRes.data)
        } catch (_) {
          /* 忽略：无权限或尚无结果时 baseline 为空，仍按「首次出现 grading_result」轮询 */
        }
        await api.post(`/grading/teacher-documents/${documentId}/auto-grade`)
        const postStartMs = Date.now()
        message.success('自动批改已开始，请稍候...')
        setGradingStatus('grading')
        startPollingForDocument({
          baselineResultUpdatedAt,
          baselineFingerprint,
          postStartMs,
        })
      } else if (isBatchResultMode) {
        if (!batchResultId) {
          message.error('批量批改结果ID不存在')
          return
        }
        let batchBaselineAt = null
        let batchBaselineFingerprint = ''
        try {
          const baselineRes = await api.get(`/grading/batch-results/${batchResultId}`, {
            params: cacheBustParams(),
          })
          batchBaselineAt = baselineRes.data.updated_at ?? baselineRes.data.created_at ?? null
          batchBaselineFingerprint = batchGradingRowFingerprint(baselineRes.data)
        } catch (_) {
          /* 忽略 */
        }
        await api.post(`/grading/batch-results/${batchResultId}/auto-grade`)
        const batchPostStartMs = Date.now()
        message.success('自动批改已开始，请稍候...')
        setGradingStatus('grading')
        startPollingForBatchResult({
          baselineUpdatedAt: batchBaselineAt,
          baselineFingerprint: batchBaselineFingerprint,
          postStartMs: batchPostStartMs,
        })
      }
    } catch (error) {
      message.error('启动自动批改失败：' + getErrorMessage(error))
    }
  }

  const startPollingForDocument = ({ baselineResultUpdatedAt, baselineFingerprint, postStartMs }) => {
    clearPollTimer()
    let attempts = 0
    const maxAttempts = 120
    const fp0 = baselineFingerprint || ''
    const ts0 = baselineResultUpdatedAt

    pollTimerRef.current = setInterval(async () => {
      attempts += 1
      if (attempts > maxAttempts) {
        clearPollTimer()
        setGradingStatus('completed')
        message.warning('等待批改结果超时，已刷新页面数据；若分数仍无变化请稍后再试或刷新浏览器。')
        void loadDocumentData()
        return
      }
      try {
        const resultRes = await api.get(`/grading/teacher-documents/${documentId}/result`, {
          params: cacheBustParams(),
        })
        const gr = resultRes.data.grading_result
        const newAt = resultRes.data.result_updated_at ?? null
        const elapsed = Date.now() - postStartMs
        const fp1 = teacherGradingResultFingerprint(resultRes.data)
        const tsNewer = !!(ts0 && newAt && isIsoStrictlyAfter(newAt, ts0))
        const fpChanged = fp1 !== fp0
        // 时间戳变新 或 批改结果内容指纹变化；至少等待 post 后 1.5s，避免误判「仍是旧数据」
        const done = !!gr && elapsed >= 1500 && (tsNewer || fpChanged)

        if (done) {
          clearPollTimer()
          setGradingStatus('completed')
          void loadDocumentData()
          setGradingCompletedShown((shown) => {
            if (!shown) {
              message.success('自动批改完成')
              return true
            }
            return shown
          })
        }
      } catch (error) {
        console.error('轮询批改状态失败:', error)
      }
    }, 5000)
  }

  const startPollingForBatchResult = ({ baselineUpdatedAt, baselineFingerprint, postStartMs }) => {
    clearPollTimer()
    let attempts = 0
    const maxAttempts = 120
    const fp0 = baselineFingerprint || ''
    const ts0 = baselineUpdatedAt

    pollTimerRef.current = setInterval(async () => {
      attempts += 1
      if (attempts > maxAttempts) {
        clearPollTimer()
        setGradingStatus('completed')
        message.warning('等待批改结果超时，已刷新页面数据；若分数仍无变化请稍后再试或刷新浏览器。')
        void loadBatchResultData()
        return
      }
      try {
        const resultRes = await api.get(`/grading/batch-results/${batchResultId}`, {
          params: cacheBustParams(),
        })
        const result = resultRes.data
        const newAt = result.updated_at ?? result.created_at ?? null
        const elapsed = Date.now() - postStartMs
        const fp1 = batchGradingRowFingerprint(result)
        const tsNewer = ts0 && newAt && isIsoStrictlyAfter(newAt, ts0)
        const fpChanged = fp1 !== fp0 && elapsed >= 1500
        const done = elapsed >= 1500 && (tsNewer || fpChanged)

        if (done) {
          clearPollTimer()
          setGradingStatus('completed')
          void loadBatchResultData()
          setGradingCompletedShown((shown) => {
            if (!shown) {
              message.success('自动批改完成')
              return true
            }
            return shown
          })
        }
      } catch (error) {
        console.error('轮询批改状态失败:', error)
      }
    }, 5000)
  }

  const handleExportPDF = async () => {
    try {
      const getFilename = () => isDocumentMode ? document?.filename : batchResult?.filename

      if (!aiResult?.grading_result) {
        message.warning('暂无批改结果可导出')
        return
      }
      const gradingResult = aiResult.grading_result
      const response = await api.post('/export/score-result-pdf', {
        filename: getFilename() || '批改结果',
        score_result: {
          score: gradingResult.total_score || 0,
          detailed_scores: gradingResult.detailed_scores || {},
          suggestion: gradingResult.improvement_suggestions || ''
        }
      }, { responseType: 'blob' })

      downloadBlob(response, `${getFilename() || '批改结果'}_评分结果.pdf`)
      message.success('导出成功')
    } catch (error) {
      console.error('导出失败:', error)
      message.error('导出失败：' + getErrorMessage(error))
    }
  }

  if (loading) {
    return <WorkspaceSkeleton />
  }

  /** 左右主栏统一高度：与视口对齐，右侧超出时在栏内滚动 */
  const workspaceStemHeight = 'clamp(380px, calc(100vh - 168px), 1040px)'

  const previewIframeStyle = {
    width: '100%',
    flex: 1,
    minHeight: 0,
    border: '1px solid var(--color-border)',
    borderRadius: 4,
    display: 'block',
  }

  return (
    <div style={{ paddingBottom: 80 }}>
      <PageHeader
        title="批改工作台"
        subtitle={isDocumentMode ? `文档: ${document?.filename || documentId}` : `批量结果: ${batchResult?.filename || batchResultId}`}
        extra={
          <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/teacher/grading')}>
            返回
          </Button>
        }
      />

      <Row gutter={[16, 16]} align="stretch">
        <Col xs={24} xl={14} xxl={15} style={{ display: 'flex' }}>
          <Card
            style={{
              flex: 1,
              width: '100%',
              minHeight: workspaceStemHeight,
              display: 'flex',
              flexDirection: 'column',
            }}
            styles={{
              body: {
                flex: 1,
                display: 'flex',
                flexDirection: 'column',
                minHeight: 0,
                padding: 12,
              },
            }}
            title={
              <Space>
                <span>报告原文</span>
                {gradingStatus === 'grading' && (
                  <Tag color="processing" icon={<ReloadOutlined spin />}>
                    正在批改中...
                  </Tag>
                )}
              </Space>
            }
            extra={
              <Button
                type="link"
                icon={<ReloadOutlined />}
                size="small"
                onClick={() => {
                  if (isBatchResultMode) loadBatchResultData()
                  else if (isDocumentMode) loadDocumentData()
                }}
              >
                刷新
              </Button>
            }
          >
            {previewHtml ? (
              <iframe
                srcDoc={previewHtml}
                sandbox=""
                style={previewIframeStyle}
                title="文档预览"
              />
            ) : (
              <div style={{ flex: 1, minHeight: 200, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                文档预览加载中...
              </div>
            )}
          </Card>
        </Col>
        <Col xs={24} xl={10} xxl={9} style={{ display: 'flex' }}>
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              flex: 1,
              width: '100%',
              minHeight: workspaceStemHeight,
              maxHeight: workspaceStemHeight,
              overflowY: 'visible',
              background: 'var(--color-bg-container)',
              borderRadius: 12,
              border: '1px solid var(--color-border-light)',
            }}
          >
            <Tabs
              defaultActiveKey="grading"
              size="small"
              style={{ height: '100%', display: 'flex', flexDirection: 'column' }}
              tabBarStyle={{ padding: '0 16px', marginBottom: 0, borderBottom: '1px solid var(--color-border-light)' }}
              items={[
                {
                  key: 'grading',
                  label: '评分',
                  children: (
                    <div style={{ padding: '0 4px 16px', overflowY: 'auto', maxHeight: `calc(${workspaceStemHeight} - 124px)` }}>
                      <Card title="教师批改" size="small" style={{ marginBottom: 16 }}>
                        <Form
                          id="grading-workspace-form"
                          form={form}
                          onFinish={handleSubmit}
                          layout="vertical"
                          onValuesChange={(changedValues, allValues) => {
                            if (gradingRules.length > 0) {
                              setTotalScore(sumWeightedScoresFromRules(allValues, gradingRules))
                            }
                          }}
                        >
                          {(() => {
                            const getAiScore = (sectionType) => {
                              const rule = gradingRules.find((r) => r.section_type === sectionType)
                              const maxScore = rule?.max_score ?? 10
                              const ds = aiResult?.grading_result?.detailed_scores?.[sectionType]
                              if (ds && typeof ds.score === 'number') return ds.score
                              const raw = aiResult?.ai_analysis?.sections?.[sectionType]
                              const section = raw || (rule ? placeholderAiSectionForRule(rule.max_score) : null)
                              if (!section) return null
                              if (section.grading_failed) return maxScore
                              const deduction = Math.min(Number(section.score_deduction) || 0, maxScore)
                              return Math.max(0, maxScore - deduction)
                            }
                            const getAiComment = (sectionType) => {
                              const rule = gradingRules.find((r) => r.section_type === sectionType)
                              const raw = aiResult?.ai_analysis?.sections?.[sectionType]
                              const section = raw || (rule ? placeholderAiSectionForRule(rule.max_score) : null)
                              if (!section) return null
                              return section.suggestion || section.reason || ''
                            }
                            if (gradingRules.length > 0) {
                              return gradingRules.map(rule => {
                                const sectionType = rule.section_type
                                const maxScore = rule.max_score || 10.0
                                const aiScore = getAiScore(sectionType)
                                const aiComment = getAiComment(sectionType)
                                const aiStored = aiSuggestionForDisplay(manualScoresCache[sectionType])
                                const aiHint = aiStored || aiComment
                                return (
                                  <div key={rule.id} style={{ marginBottom: 16, padding: 12, border: '1px solid var(--color-border-light)', borderRadius: 8 }}>
                                    <Form.Item
                                      name={`score_${sectionType}`}
                                      label={
                                        <Space>
                                          <span><strong>{ruleDisplayLabel(rule, sectionType)}</strong>（满分 {maxScore} 分）</span>
                                          {aiScore !== null && (
                                            <Tag color="blue" style={{ cursor: 'pointer' }} onClick={() => {
                                              form.setFieldsValue({ [`score_${sectionType}`]: aiScore })
                                              if (aiComment) {
                                                form.setFieldsValue({ [`comment_${sectionType}`]: aiComment })
                                              }
                                            }}>
                                              AI建议: {aiScore.toFixed(1)}分
                                            </Tag>
                                          )}
                                        </Space>
                                      }
                                      rules={[{ required: true, message: `请输入${ruleDisplayLabel(rule, sectionType)}的分数` }]}
                                    >
                                      <InputNumber min={0} max={maxScore} step={0.1} style={{ width: '100%' }} precision={1} />
                                    </Form.Item>
                                    {aiHint ? (
                                      <div style={{ fontSize: 12, color: 'var(--color-text-secondary)', marginBottom: 8, padding: 8, background: 'var(--color-bg-secondary)', borderRadius: 6 }}>
                                        <strong>AI 改进建议：</strong>
                                        <span style={{ marginLeft: 6 }}>{aiHint}</span>
                                      </div>
                                    ) : null}
                                    <Form.Item name={`comment_${sectionType}`} label={`${ruleDisplayLabel(rule, sectionType)} - 教师评语`}>
                                      <TextArea rows={3} placeholder="教师评语（与上方 AI 建议区分）" />
                                    </Form.Item>
                                    {rule.description && (
                                      <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)', marginTop: -8, marginBottom: 8 }}>
                                        {rule.description}
                                      </div>
                                    )}
                                  </div>
                                )
                              })
                            } else {
                              return (
                                <Alert
                                  message="未找到评分规则"
                                  description="请先在规则配置页面创建并启用评分规则"
                                  type="warning"
                                  showIcon
                                />
                              )
                            }
                          })()}
                          {gradingRules.length > 0 && (
                            <Form.Item label="总分预览">
                              <div style={{ padding: 12, background: 'var(--color-bg-secondary)', borderRadius: 8 }}>
                                <div style={{ fontSize: 18, fontWeight: 'bold', color: 'var(--color-primary)' }}>
                                  总分: {totalScore.toFixed(2)} 分
                                </div>
                                <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)', marginTop: 4 }}>
                                  各章节得分之和，与自动批改一致
                                </div>
                              </div>
                            </Form.Item>
                          )}
                          <Form.Item name="overall_comment" label="总体评语" initialValue={isDocumentMode ? (aiResult?.grading_result?.improvement_suggestions || '') : (isBatchResultMode ? (batchResult?.overall_comment || aiResult?.grading_result?.improvement_suggestions || '') : '')}>
                            <TextArea rows={4} placeholder="输入总体评语" />
                          </Form.Item>
                        </Form>
                      </Card>

                      <Card title="学生信息" size="small" extra={
                        <Button type="link" icon={<EditOutlined />} size="small" onClick={handleEditMetadata}>
                          编辑元数据
                        </Button>
                      }>
                        <Descriptions column={1} size="small">
                          <Descriptions.Item label="姓名">
                            {isBatchResultMode ? (batchResult?.student_name || '-') : (document?.student_name || document?.author || '-')}
                          </Descriptions.Item>
                          <Descriptions.Item label="学号">
                            {isBatchResultMode ? (batchResult?.student_id || '-') : (document?.student_id || '-')}
                          </Descriptions.Item>
                          <Descriptions.Item label="课程名称">
                            {isBatchResultMode ? (batchResult?.course_name || '-') : (document?.course_name || '-')}
                          </Descriptions.Item>
                          {isBatchResultMode && batchResult?.filename && (
                            <Descriptions.Item label="文件名">{batchResult.filename}</Descriptions.Item>
                          )}
                          {isDocumentMode && document?.filename && (
                            <Descriptions.Item label="文件名">{document.filename}</Descriptions.Item>
                          )}
                          {isDocumentMode && (
                            <>
                              <Descriptions.Item label="文档标题">{document?.title || document?.filename || '-'}</Descriptions.Item>
                              <Descriptions.Item label="页数">{document?.page_count || '-'}</Descriptions.Item>
                              <Descriptions.Item label="字数">{document?.word_count ? document.word_count.toLocaleString() : '-'}</Descriptions.Item>
                            </>
                          )}
                          {metadata?.document_title && (
                            <Descriptions.Item label="文档标题">{metadata.document_title}</Descriptions.Item>
                          )}
                        </Descriptions>
                      </Card>
                    </div>
                  ),
                },
                {
                  key: 'ai',
                  label: 'AI 结果',
                  disabled: !aiResult,
                  children: (
                    <div style={{ padding: '0 4px 16px', overflowY: 'auto', maxHeight: `calc(${workspaceStemHeight} - 124px)` }}>
                      {gradingStatus === 'grading' && !aiResult && (
                        <Card size="small" style={{ marginBottom: 16 }}>
                          <Alert
                            message="正在自动批改中..."
                            description="AI正在分析文档内容，请稍候。批改完成后会自动更新结果。"
                            type="info"
                            icon={<ReloadOutlined spin />}
                            showIcon
                          />
                        </Card>
                      )}
                      {aiResult && (
                        <Collapse defaultActiveKey={['0']} size="small">
                          {(gradingRules.length > 0
                            ? sortGradingRulesByPriority(gradingRules)
                            : Object.keys(aiResult.ai_analysis?.sections || {}).map((st) => ({
                                id: st, section_type: st, max_score: 10,
                              }))
                          ).map((rule) => {
                            const sectionType = rule.section_type
                            const rawSection = aiResult.ai_analysis?.sections?.[sectionType]
                            const section = rawSection || placeholderAiSectionForRule(rule.max_score)
                            const sectionName = ruleDisplayLabel(rule, sectionType)
                            const maxScore = rule.max_score || section.max_score || 10
                            const gradingFailed = !!section.grading_failed
                            const dsRow = aiResult?.grading_result?.detailed_scores?.[sectionType]
                            const deduction = dsRow != null && dsRow.deduction != null
                              ? Number(dsRow.deduction)
                              : Math.min(Number(section.score_deduction) || 0, maxScore)
                            const unmatchedSection = !!section.unmatched_section
                            const aiPanelSectionScore = computeAiPanelSectionScore(maxScore, gradingFailed, dsRow, deduction)
                            return (
                              <Panel
                                header={
                                  <AISectionPanelHeader
                                    sectionName={sectionName}
                                    maxScore={maxScore}
                                    gradingFailed={gradingFailed}
                                    unmatchedSection={unmatchedSection}
                                    aiScore={aiPanelSectionScore}
                                  />
                                }
                                key={rule.id ?? sectionType}
                              >
                                {unmatchedSection && (
                                  <Alert type="info" showIcon message="该评分规则在文档中未匹配到对应章节，AI 未批改正文；当前按该节满分扣减展示，请人工核对。" style={{ marginBottom: 12 }} />
                                )}
                                {gradingFailed && (
                                  <Alert type="warning" showIcon message="该章节 AI 评分未通过校验，已按满分暂计，请人工复核。" style={{ marginBottom: 12 }} />
                                )}
                                <div style={{ marginBottom: 12 }}>
                                  <div style={{ marginBottom: 8 }}>
                                    <strong style={{ color: 'var(--color-error)' }}>扣分原因：</strong>
                                    <div style={{ marginTop: 4, padding: 8, background: 'var(--color-deduction)', borderRadius: 6 }}>
                                      {section.reason || '无'}
                                    </div>
                                  </div>
                                  <div>
                                    <strong style={{ color: 'var(--color-primary)' }}>改进建议：</strong>
                                    <div style={{ marginTop: 4, padding: 8, background: 'var(--color-suggestion)', borderRadius: 6 }}>
                                      {section.suggestion || '无'}
                                    </div>
                                  </div>
                                  {Array.isArray(section.details) && section.details.length > 0 && (
                                    <div style={{ marginTop: 8 }}>
                                      <strong>分项扣分：</strong>
                                      <ul style={{ marginTop: 4, paddingLeft: 20 }}>
                                        {section.details.map((d, idx) => (
                                          <li key={idx} style={{ fontSize: 12, color: 'var(--color-text-secondary)' }}>
                                            {typeof d === 'object' && d !== null
                                              ? [d.item, d.deduction != null ? `扣${d.deduction}分` : '', d.reason].filter(Boolean).join(' — ')
                                              : String(d)}
                                          </li>
                                        ))}
                                      </ul>
                                    </div>
                                  )}
                                  {section.examples && section.examples.length > 0 && (
                                    <div style={{ marginTop: 8 }}>
                                      <strong>示例：</strong>
                                      <ul style={{ marginTop: 4, paddingLeft: 20 }}>
                                        {section.examples.map((example, idx) => (
                                          <li key={idx} style={{ fontSize: 12, color: 'var(--color-text-secondary)' }}>{example}</li>
                                        ))}
                                      </ul>
                                    </div>
                                  )}
                                </div>
                              </Panel>
                            )
                          })}
                        </Collapse>
                      )}
                    </div>
                  ),
                },
                {
                  key: 'sections',
                  label: `章节 (${sections.length})`,
                  disabled: sections.length === 0,
                  children: (
                    <div style={{ padding: '0 4px 16px', overflowY: 'auto', maxHeight: `calc(${workspaceStemHeight} - 124px)` }}>
                      {sections.length > 0 ? (
                        <Collapse
                          defaultActiveKey={['0']}
                          size="small"
                          items={sections.map((section, index) => ({
                            key: index.toString(),
                            label: (
                              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%' }}>
                                <span style={{ fontWeight: 'bold' }}>{section.name || section.key}</span>
                                <Tag color="blue">{section.content_length || 0} 字</Tag>
                              </div>
                            ),
                            children: (
                              <div style={{
                                padding: 12,
                                background: 'var(--color-bg-container)',
                                borderRadius: 6,
                                maxHeight: 420,
                                overflowY: 'auto',
                                whiteSpace: 'pre-wrap',
                                wordBreak: 'break-word',
                                lineHeight: 1.8,
                              }}>
                                {section.content || section.preview || '暂无内容'}
                              </div>
                            ),
                          }))}
                        />
                      ) : (
                        <div style={{ textAlign: 'center', padding: 32, color: 'var(--color-text-tertiary)' }}>
                          暂无文档章节内容
                        </div>
                      )}
                    </div>
                  ),
                },
              ]}
            />
          </div>
        </Col>
      </Row>

      <Affix offsetBottom={0}>
        <div
          style={{
            background: 'var(--color-bg-container)',
            padding: '12px 16px',
            borderTop: '1px solid var(--color-border-light)',
            boxShadow: '0 -4px 12px var(--glass-shadow)',
            display: 'flex',
            justifyContent: 'center',
          }}
        >
          <Space wrap size="middle">
            {gradingStatus !== 'grading' && (
              <Button
                type="primary"
                onClick={handleAutoGrade}
                icon={<ReloadOutlined />}
              >
                {aiResult?.grading_result ? '重新自动批改' : '开始自动批改'}
              </Button>
            )}
            <Button type="primary" htmlType="submit" form="grading-workspace-form">
              保存批改
            </Button>
            {(isBatchResultMode || (isDocumentMode && aiResult)) && (
              <Button onClick={handleExportPDF} icon={<FileTextOutlined />}>
                导出PDF
              </Button>
            )}
          </Space>
        </div>
      </Affix>
      
      <Modal
        title="编辑元数据"
        open={metadataModalVisible}
        onOk={handleMetadataSubmit}
        onCancel={() => setMetadataModalVisible(false)}
        okText="保存"
        cancelText="取消"
        confirmLoading={metadataLoading}
        width={600}
      >
        <Form form={metadataForm} layout="vertical">
          <Form.Item name="filename" label="文件名">
            <Input placeholder="选填；留空保存时不修改当前文件名" />
          </Form.Item>
          <Form.Item
            name="student_id"
            label="学号"
          >
            <Input placeholder="请输入学号" />
          </Form.Item>
          <Form.Item
            name="student_name"
            label="学生姓名"
          >
            <Input placeholder="请输入学生姓名" />
          </Form.Item>
          <Form.Item
            name="course_name"
            label="课程名称"
          >
            <Input placeholder="请输入课程名称" />
          </Form.Item>
        </Form>
      </Modal>

    </div>
  )
}

export default GradingWorkspace

