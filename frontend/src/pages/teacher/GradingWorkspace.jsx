import React, { useState, useEffect } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Card, Row, Col, Form, InputNumber, Input, Button, Collapse, message, Space, Tag, Descriptions, Modal, Table, Alert, Progress, Divider } from 'antd'
import { ArrowLeftOutlined, CheckOutlined, CloseOutlined, EditOutlined, ReloadOutlined, FileSearchOutlined, FileTextOutlined } from '@ant-design/icons'
import api, { getErrorMessage } from '../../services/api'
import { ruleDisplayLabel } from '../../utils/gradingRuleDisplay'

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

/** AI 折叠面板标题：教师表单分数优先，不因 grading_failed 强制显示 0（与后端 merge 一致） */
function AISectionPanelHeader({ form, sectionType, sectionName, maxScore, gradingFailed, deduction }) {
  const watched = Form.useWatch(`score_${sectionType}`, form)
  const ded = deduction || 0
  let score
  if (watched !== undefined && watched !== null && !Number.isNaN(Number(watched))) {
    score = Math.max(0, Math.min(Number(watched), maxScore))
  } else if (gradingFailed) {
    score = 0
  } else {
    score = Math.max(0, maxScore - ded)
  }
  const showFailedTag = gradingFailed && (watched === undefined || watched === null || Number(watched) === 0)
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
        {showFailedTag && <Tag color="red">批改失败</Tag>}
        <span style={{ color: '#999', fontSize: '12px' }}>
          扣{dispDeduction.toFixed(1)}分
        </span>
      </Space>
    </div>
  )
}

const GradingWorkspace = () => {
  const { id, documentId, batchResultId } = useParams()
  const navigate = useNavigate()
  const [submission, setSubmission] = useState(null)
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
  const [similarityResult, setSimilarityResult] = useState(null)
  const [similarityLoading, setSimilarityLoading] = useState(false)
  const [gradingStatus, setGradingStatus] = useState(null) // 'idle', 'grading', 'completed'
  const [pollingInterval, setPollingInterval] = useState(null)
  const [gradingCompletedShown, setGradingCompletedShown] = useState(false) // 防止重复显示批改完成消息
  const [gradingRules, setGradingRules] = useState([]) // 动态评分规则
  const [totalScore, setTotalScore] = useState(0) // 各章得分之和
  const [manualScoresCache, setManualScoresCache] = useState({}) // 用于展示 AI 建议与字段拆分
  const isDocumentMode = !!documentId // 是否为文档模式
  const isBatchResultMode = !!batchResultId // 是否为批量批改结果模式

  useEffect(() => {
    if (isBatchResultMode) {
      loadBatchResultData()
    } else if (isDocumentMode) {
      loadDocumentData()
    } else {
      loadGradingRules().then(() => {
        loadData()
      })
    }
    loadSimilarityResult() // 加载查重结果（如果有的话）

    // 清理函数
    return () => {
      if (pollingInterval) {
        clearInterval(pollingInterval)
      }
    }
  }, [id, documentId, batchResultId])
  
  const loadGradingRules = async (submissionId = null) => {
    try {
      // 文档模式和批量批改结果模式直接获取所有启用的规则
      if (isDocumentMode || isBatchResultMode) {
        const response = await api.get('/grading-rules', {
          params: { is_active: true }
        })
        setGradingRules(Array.isArray(response.data) ? response.data : [])
        return response.data || []
      }
      
      // 提交模式使用submission_id获取规则
      const targetId = submissionId || id
      if (!targetId || targetId === 'undefined') {
        // 如果id无效，获取所有启用的规则
        const response = await api.get('/grading-rules', {
          params: { is_active: true }
        })
        setGradingRules(Array.isArray(response.data) ? response.data : [])
        return response.data || []
      }
      
      const response = await api.get(`/grading/submissions/${targetId}/rules`)
      setGradingRules(Array.isArray(response.data) ? response.data : [])
      return response.data
    } catch (error) {
      console.error('加载评分规则失败:', error)
      // 失败时尝试获取所有启用的规则
      try {
        const response = await api.get('/grading-rules', {
          params: { is_active: true }
        })
        setGradingRules(Array.isArray(response.data) ? response.data : [])
        return response.data || []
      } catch (e) {
        setGradingRules([])
        return []
      }
    }
  }

  const loadBatchResultData = async () => {
    try {
      setLoading(true)
      // 加载批量批改结果
      const resultRes = await api.get(`/grading/batch-results/${batchResultId}`)
      setBatchResult(resultRes.data)
      
      const rulesLoaded = await loadGradingRules()
      
      // 解析AI分析结果
      let aiAnalysis = null
      if (resultRes.data.ai_analysis_json) {
        try {
          aiAnalysis = JSON.parse(resultRes.data.ai_analysis_json)
        } catch (e) {
          console.error('解析AI分析结果失败:', e)
        }
      }
      
      // 设置AI结果
      if (aiAnalysis) {
        setAiResult({
          grading_result: {
            total_score: resultRes.data.total_score || 0,
            detailed_scores: aiAnalysis.sections || {},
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
        setManualScoresCache({})
        const rules = Array.isArray(rulesLoaded) ? rulesLoaded : []
        rules.forEach(rule => {
          const sectionType = rule.section_type
          if (aiAnalysis.sections[sectionType]) {
            const section = aiAnalysis.sections[sectionType]
            const maxScore = rule.max_score || 10
            const deduction = section.score_deduction || 0
            const failed = !!section.grading_failed
            initialValues[`score_${sectionType}`] = failed ? 0 : Math.max(0, maxScore - deduction)
            initialValues[`comment_${sectionType}`] = section.suggestion || ''
          }
        })
      }
      
      initialValues.overall_comment = resultRes.data.overall_comment || ''

      // 延迟设置表单值，确保Form组件已渲染
      setTimeout(() => {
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
            // 转换为前端期望的格式
            const matchedSections = Object.keys(aiAnalysis.matched_sections).map((sectionName, index) => ({
              key: sectionName,
              name: sectionName,
              content: aiAnalysis.matched_sections[sectionName],
              content_length: aiAnalysis.matched_sections[sectionName].length,
              index: index
            }))
            setSections(matchedSections)
          } else {
            // 降级到原始sections API
            const sectionsRes = await api.get(`/document/batch-results/${batchResultId}/sections`)
            if (sectionsRes.data && sectionsRes.data.sections) {
              setSections(sectionsRes.data.sections)
            }
          }
        } else {
          // 如果没有ai_analysis_json，降级到原始sections API
          const sectionsRes = await api.get(`/document/batch-results/${batchResultId}/sections`)
          if (sectionsRes.data && sectionsRes.data.sections) {
            setSections(sectionsRes.data.sections)
          }
        }
      } catch (error) {
        console.error('加载章节信息失败:', error)
        // 章节加载失败时不影响其他功能
      }

      // 加载文档预览
      try {
        const previewRes = await fetch(`/api/document/batch-results/${batchResultId}/preview`)
        const previewHtmlContent = await previewRes.text()
        setPreviewHtml(previewHtmlContent)
      } catch (error) {
        console.error('加载文档预览失败:', error)
        // 预览加载失败时不影响其他功能
      }
    } catch (error) {
      console.error('加载批量批改结果失败:', error)
      if (error.response?.status === 404) {
        message.error('批改结果不存在')
        navigate('/teacher/grading')
      } else {
        message.error('加载失败：' + getErrorMessage(error))
      }
    } finally {
      setLoading(false)
    }
  }

  const loadDocumentData = async () => {
    try {
      setLoading(true)
      // 加载文档信息
      const docRes = await api.get(`/files/teacher/${documentId}`)
      setDocument(docRes.data)
      
      const rulesLoaded = await loadGradingRules()
      
      // 加载批改结果
      try {
        const resultRes = await api.get(`/grading/teacher-documents/${documentId}/result`)
        if (resultRes.data.grading_result) {
          setAiResult({ 
            grading_result: resultRes.data.grading_result,
            ai_analysis: resultRes.data.grading_result.ai_analysis || { sections: {} }
          })
          // 设置表单初始值
          const gradingResult = resultRes.data.grading_result
          const initialValues = {}
          
          // 优先使用detailed_scores，如果没有则使用manual_scores
          const scores = gradingResult.detailed_scores || gradingResult.manual_scores || {}
          Object.keys(scores).forEach(sectionType => {
            const scoreInfo = scores[sectionType]
            initialValues[`score_${sectionType}`] = scoreInfo.score || 0
            initialValues[`comment_${sectionType}`] = initialTeacherCommentField(scoreInfo) || scoreInfo.suggestion || ''
          })
          setManualScoresCache(scores)
          
          initialValues.overall_comment = gradingResult.improvement_suggestions || ''
          form.setFieldsValue(initialValues)
          
          const total = sumWeightedScoresFromRules(initialValues, rulesLoaded || gradingRules || [])
          setTotalScore(total)
        }
      } catch (error) {
        // 批改结果可能不存在，忽略错误
        console.log('未找到批改结果')
      }
      
      // 加载预览
      try {
        const previewRes = await fetch(`/api/document/teacher/${documentId}/preview`)
        if (previewRes.ok) {
          const html = await previewRes.text()
          setPreviewHtml(html)
        }
      } catch (error) {
        console.error('加载预览失败:', error)
      }
      
      // 设置元数据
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
        const sectionsRes = await api.get(`/document/teacher/${documentId}/sections`)
        setSections(sectionsRes.data.sections || [])
      } catch (error) {
        console.error('加载章节失败:', error)
      }
    } catch (error) {
      console.error('加载文档数据失败:', error)
      message.error('加载文档失败: ' + getErrorMessage(error))
    } finally {
      setLoading(false)
    }
  }
  
  const checkGradingStatus = async () => {
    try {
      const submissionRes = await api.get(`/submissions/${id}`)
      const gradingResult = submissionRes.data?.grading_result
      
      // 如果批改结果存在但分数为0且没有AI分析，可能正在批改中
      if (gradingResult && gradingResult.total_score === 0 && !gradingResult.ai_analysis_json) {
        setGradingStatus('grading')
        // 开始轮询
        startPolling()
      } else if (gradingResult && gradingResult.ai_analysis_json) {
        setGradingStatus('completed')
      } else {
        setGradingStatus('idle')
      }
    } catch (error) {
      console.error('检查批改状态失败:', error)
    }
  }
  
  const startPolling = () => {
    // 每5秒轮询一次
    const interval = setInterval(async () => {
      try {
        const submissionRes = await api.get(`/submissions/${id}`)
        const gradingResult = submissionRes.data?.grading_result

        if (gradingResult && gradingResult.ai_analysis_json) {
          // 批改完成
          setGradingStatus('completed')
          clearInterval(interval)
          setPollingInterval(null)
          // 重新加载数据
          loadData()
          // 只有在首次检测到完成时才显示消息，避免重复显示
          if (!gradingCompletedShown) {
            setGradingCompletedShown(true)
            message.success('自动批改完成')
          }
        }
      } catch (error) {
        console.error('轮询批改状态失败:', error)
      }
    }, 5000)
    
    setPollingInterval(interval)
  }

  const loadData = async () => {
    try {
      const submissionRes = await api.get(`/submissions/${id}`)
      
      // 检查数据是否存在
      if (!submissionRes || !submissionRes.data) {
        message.warning('未找到提交信息')
        setSubmission(null)
        return
      }
      
      setSubmission(submissionRes.data)
      
      const latestVersion = submissionRes.data?.versions?.[submissionRes.data.versions.length - 1]
      
      // 加载AI结果
      let aiRes = null
      try {
        aiRes = await api.get(`/grading/submissions/${id}/ai-result`)
      } catch (error) {
        // AI结果可能不存在，忽略错误
      }
      
      // 加载预览
      let previewHtmlContent = ''
      if (latestVersion) {
        try {
          const previewRes = await fetch(`/api/document/submissions/${latestVersion.id}/preview`)
          previewHtmlContent = await previewRes.text()
        } catch (error) {
          // 预览可能失败，忽略错误
        }
      }
      if (aiRes && aiRes.data) {
        setAiResult(aiRes.data)
      }
      
      // 设置表单初始值（优先使用已有批改结果，否则使用AI建议）
      const initialValues = {}
      
      if (submissionRes.data?.grading_result) {
        const result = submissionRes.data.grading_result
        
        // 使用 manual_scores_json（动态评分结果）
        if (result.manual_scores_json) {
          try {
            const manualScores = JSON.parse(result.manual_scores_json)
            setManualScoresCache(manualScores)
            Object.keys(manualScores).forEach(sectionType => {
              const scoreInfo = manualScores[sectionType]
              initialValues[`score_${sectionType}`] = scoreInfo.score || 0
              initialValues[`comment_${sectionType}`] = initialTeacherCommentField(scoreInfo)
            })
          } catch (e) {
            console.error('解析manual_scores_json失败:', e)
          }
        }
        
        initialValues.overall_comment = result.overall_comment || ''
        // 仅有自动批改、尚无教师 manual_scores 时，从 AI 填初始分（批改失败节为 0）
        if (!result.manual_scores_json && result.ai_analysis_json) {
          try {
            const aiFromDb = JSON.parse(result.ai_analysis_json)
            const sections = aiFromDb.sections || {}
            Object.keys(sections).forEach(sectionType => {
              if (initialValues[`score_${sectionType}`] !== undefined) return
              const section = sections[sectionType]
              const maxScore = section.max_score || 10
              const deduction = section.score_deduction || 0
              const failed = !!section.grading_failed
              initialValues[`score_${sectionType}`] = failed ? 0 : Math.max(0, maxScore - deduction)
              initialValues[`comment_${sectionType}`] = section.suggestion || ''
            })
          } catch (e) {
            console.error('解析 ai_analysis_json 失败:', e)
          }
        }
      } else if (aiRes && aiRes.data) {
        // 使用AI建议设置初始值（无 grading_result 记录时）
        const aiAnalysis = aiRes.data.ai_analysis
        if (aiAnalysis && aiAnalysis.sections) {
          Object.keys(aiAnalysis.sections).forEach(sectionType => {
            const section = aiAnalysis.sections[sectionType]
            const maxScore = section.max_score || 10
            const deduction = section.score_deduction || 0
            const failed = !!section.grading_failed
            initialValues[`score_${sectionType}`] = failed ? 0 : Math.max(0, maxScore - deduction)
            initialValues[`comment_${sectionType}`] = section.suggestion || ''
          })
        }
      }
      
      form.setFieldsValue(initialValues)
      
      // 计算初始总分（延迟执行，确保规则已加载）
      setTimeout(() => {
        const vals = form.getFieldsValue()
        if (gradingRules.length > 0) {
          setTotalScore(sumWeightedScoresFromRules(vals, gradingRules))
        }
      }, 100)
      
      if (previewHtmlContent) {
        setPreviewHtml(previewHtmlContent)
      }
      
      // Load metadata if version exists
      if (latestVersion) {
        try {
          const metadataRes = await api.get(`/submissions/versions/${latestVersion.id}/metadata`)
          setMetadata(metadataRes.data)
        } catch (error) {
          console.error('加载元数据失败:', error)
        }
        
        // 加载章节信息
        try {
          const sectionsRes = await api.get(`/document/submissions/${latestVersion.id}/sections`)
          setSections(sectionsRes.data.sections || [])
        } catch (error) {
          console.error('加载章节失败:', error)
        }
      }
    } catch (error) {
      console.error('加载数据失败:', error)
      const errorMsg = getErrorMessage(error)
      
      // 如果是404，说明数据不存在，这是正常的
      if (error.response?.status === 404) {
        message.warning('未找到相关数据')
        setSubmission(null)
      } else {
        message.error('加载失败: ' + errorMsg)
      }
    } finally {
      setLoading(false)
    }
  }
  
  const handleEditMetadata = () => {
    // 根据模式设置表单初始值
    if (isBatchResultMode && batchResult) {
      metadataForm.setFieldsValue({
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
        student_id: document.student_id || docMeta.student_id || '',
        student_name: document.student_name || document.author || docMeta.student_name || '',
        course_name: document.course_name || docMeta.course_name || '',
        assignment_title: docMeta.assignment_title || '',
        document_title: document.title || docMeta.document_title || '',
      })
    } else if (metadata) {
      metadataForm.setFieldsValue({
        student_id: metadata.student_id || '',
        student_name: metadata.student_name || '',
        course_name: metadata.course_name || '',
      })
    }
    setMetadataModalVisible(true)
  }
  
  const handleMetadataSubmit = async () => {
    try {
      const values = await metadataForm.validateFields()
      setMetadataLoading(true)
      
      if (isBatchResultMode) {
        // 批量批改结果模式：直接写入 batch_grading_results 表的 student_name/student_id/course_name
        await api.put(`/grading/batch-results/${batchResultId}/metadata`, {
          student_name: values.student_name ?? '',
          student_id: values.student_id ?? '',
          course_name: values.course_name ?? '',
        })
        message.success('元数据更新成功')
        setMetadataModalVisible(false)
        await loadBatchResultData()
      } else if (isDocumentMode) {
        // 教师文档模式：调用 files 的 teacher 更新接口
        // 映射：student_name/student_id/course_name -> 表字段；document_title -> title；assignment_title -> metadata_json
        await api.put(`/files/teacher/${documentId}`, {
          student_name: values.student_name ?? '',
          student_id: values.student_id ?? '',
          course_name: values.course_name ?? '',
          title: values.document_title ?? document?.title ?? '',  // 同步到 document.title，保证展示一致
          custom_fields: {
            assignment_title: values.assignment_title ?? '',
            document_title: values.document_title ?? '',
          },
        })
        message.success('元数据更新成功')
        setMetadataModalVisible(false)
        await loadDocumentData()
      } else {
        // 提交模式：需要 submission.versions
        const latestVersion = submission?.versions?.[submission.versions.length - 1]
        if (!latestVersion) {
          message.error('未找到提交版本')
          return
        }
        await api.put(`/submissions/versions/${latestVersion.id}/metadata`, values)
        message.success('元数据更新成功')
        setMetadataModalVisible(false)
        const metadataRes = await api.get(`/submissions/versions/${latestVersion.id}/metadata`)
        setMetadata(metadataRes.data)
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
      } else {
        await api.post(`/grading/submissions/${id}/manual-grade`, {
          scores,
          overall_comment: values.overall_comment || ''
        })
        message.success('批改完成')
        navigate('/teacher/grading')
      }
    } catch (error) {
      message.error('提交失败：' + getErrorMessage(error))
    }
  }

  const handleAutoGrade = async () => {
    try {
      // 重置完成标志，允许显示新的批改完成消息
      setGradingCompletedShown(false)

      if (isDocumentMode) {
        if (!documentId) {
          message.error('文档ID不存在')
          return
        }
        await api.post(`/grading/teacher-documents/${documentId}/auto-grade`)
        message.success('自动批改已开始，请稍候...')
        setGradingStatus('grading')
        // 开始轮询
        startPollingForDocument()
      } else if (isBatchResultMode) {
        if (!batchResultId) {
          message.error('批量批改结果ID不存在')
          return
        }
        await api.post(`/grading/batch-results/${batchResultId}/auto-grade`)
        message.success('自动批改已开始，请稍候...')
        setGradingStatus('grading')
        // 开始轮询
        startPollingForBatchResult()
      } else {
        if (!id) {
          message.error('提交ID不存在')
          return
        }
        await api.post(`/grading/submissions/${id}/auto-grade`)
        message.success('自动批改已开始，请稍候...')
        setGradingStatus('grading')
        startPolling()
      }
    } catch (error) {
      message.error('启动自动批改失败：' + getErrorMessage(error))
    }
  }

  const startPollingForDocument = () => {
    const interval = setInterval(async () => {
      try {
        const resultRes = await api.get(`/grading/teacher-documents/${documentId}/result`)
        if (resultRes.data.grading_result) {
          setGradingStatus('completed')
          clearInterval(interval)
          setPollingInterval(null)
          loadDocumentData()
          // 只有在首次检测到完成时才显示消息，避免重复显示
          if (!gradingCompletedShown) {
            setGradingCompletedShown(true)
            message.success('自动批改完成')
          }
        }
      } catch (error) {
        console.error('轮询批改状态失败:', error)
      }
    }, 5000)
    setPollingInterval(interval)
  }

  const startPollingForBatchResult = () => {
    const interval = setInterval(async () => {
      try {
        // 重新加载批量批改结果数据
        const resultRes = await api.get(`/grading/batch-results/${batchResultId}`)
        const result = resultRes.data

        // 检查是否有批改结果（通过ai_analysis_json或其他批改字段来判断）
        if (result.ai_analysis_json || (result.total_score !== null && result.total_score !== 0)) {
          setGradingStatus('completed')
          clearInterval(interval)
          setPollingInterval(null)
          loadBatchResultData()
          // 只有在首次检测到完成时才显示消息，避免重复显示
          if (!gradingCompletedShown) {
            setGradingCompletedShown(true)
            message.success('自动批改完成')
          }
        }
      } catch (error) {
        console.error('轮询批改状态失败:', error)
      }
    }, 5000)
    setPollingInterval(interval)
  }

  const handleExportPDF = async () => {
    try {
      if (isDocumentMode) {
        // 文档模式：从文档metadata获取批改结果，导出为PDF
        if (!aiResult?.grading_result) {
          message.warning('暂无批改结果可导出')
          return
        }
        // 使用PDF导出API
        const gradingResult = aiResult.grading_result
        const response = await api.post('/export/score-result-pdf', {
          filename: document?.filename || '批改结果',
          score_result: {
            score: gradingResult.total_score || 0,
            detailed_scores: gradingResult.detailed_scores || {},
            suggestion: gradingResult.improvement_suggestions || ''
          }
        }, {
          responseType: 'blob'
        })
        
        const url = window.URL.createObjectURL(new Blob([response.data], { type: 'application/pdf' }))
        const link = window.document.createElement('a')
        link.href = url
        link.setAttribute('download', `${document?.filename || '批改结果'}_评分结果.pdf`)
        window.document.body.appendChild(link)
        link.click()
        link.remove()
        window.URL.revokeObjectURL(url)
        message.success('导出成功')
      } else {
        // 提交模式：使用PDF导出
        const response = await api.get(`/grading/submissions/${id}/export-pdf`, {
          responseType: 'blob'
        })
        const url = window.URL.createObjectURL(new Blob([response.data], { type: 'application/pdf' }))
        const link = window.document.createElement('a')
        link.href = url
        const studentName = metadata?.student_name || submission?.student?.name || '学生'
        link.setAttribute('download', `${studentName}_批改报告.pdf`)
        window.document.body.appendChild(link)
        link.click()
        link.remove()
        window.URL.revokeObjectURL(url)
        message.success('导出成功')
      }
    } catch (error) {
      console.error('导出失败:', error)
      message.error('导出失败：' + getErrorMessage(error))
    }
  }

  const loadSimilarityResult = async () => {
    if (isDocumentMode) {
      // 文档模式不支持查重
      return
    }
    try {
      let response;
      if (isBatchResultMode) {
        // 批量结果模式：调用批量结果查重结果API
        response = await api.get(`/similarity/batch-results/${batchResultId}/result`)
      } else {
        // 普通模式：调用提交查重结果API
        response = await api.get(`/similarity/submissions/${id}/result`)
      }
      setSimilarityResult(response.data)
    } catch (error) {
      if (error.response?.status !== 404) {
        console.error('加载查重结果失败:', error)
      }
      // 404 means no result yet, which is fine
    }
  }

  const handleCheckSimilarity = async () => {
    try {
      setSimilarityLoading(true)

      if (isBatchResultMode) {
        // 批量结果模式：使用批量结果查重API
        await api.post(`/similarity/batch-results/${batchResultId}/check`, null, {
          params: { check_scope: 'all' }
        })
      } else {
        // 普通模式：使用提交查重API
        await api.post(`/similarity/submissions/${id}/check`, null, {
          params: { check_scope: 'all' }
        })
      }

      message.success('查重完成')
      await loadSimilarityResult()
    } catch (error) {
      message.error('查重失败：' + getErrorMessage(error))
    } finally {
      setSimilarityLoading(false)
    }
  }

  if (loading) {
    return <div style={{ textAlign: 'center', padding: '50px' }}>加载中...</div>
  }

  const latestVersion = submission?.versions?.[submission.versions.length - 1]
  const displayInfo = isBatchResultMode ? batchResult : (isDocumentMode ? document : submission)

  return (
    <div>
      <div style={{ marginBottom: 16, display: 'flex', alignItems: 'center', gap: 16 }}>
        <Button
          icon={<ArrowLeftOutlined />}
          onClick={() => navigate('/teacher/grading')}
        >
          返回
        </Button>
        <h2>批改工作台</h2>
      </div>

      <Row gutter={16}>
        <Col span={16}>
          <Card 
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
            style={{ marginBottom: 16 }}
            extra={
              <Button
                type="link"
                icon={<ReloadOutlined />}
                size="small"
                onClick={() => {
                  const latestVersion = submission?.versions?.[submission.versions.length - 1]
                  if (latestVersion) {
                    loadData()
                  }
                }}
              >
                刷新
              </Button>
            }
          >
            {previewHtml ? (
              <iframe
                srcDoc={previewHtml}
                style={{ width: '100%', height: '700px', border: '1px solid #d9d9d9', borderRadius: '4px' }}
                title="文档预览"
              />
            ) : (
              <div style={{ textAlign: 'center', padding: '50px' }}>文档预览加载中...</div>
            )}
          </Card>
        </Col>
        <Col span={8}>
          <Card 
            title="学生信息" 
            extra={
              <Button 
                type="link" 
                icon={<EditOutlined />} 
                size="small"
                onClick={handleEditMetadata}
              >
                编辑元数据
              </Button>
            }
            style={{ marginBottom: 16 }}
          >
            <Descriptions column={1} size="small">
              <Descriptions.Item label="姓名">
                {isBatchResultMode ? (batchResult?.student_name || '-') : (isDocumentMode ? (document?.student_name || document?.author || '-') : (metadata?.student_name || submission?.student?.name || '-'))}
              </Descriptions.Item>
              <Descriptions.Item label="学号">
                {isBatchResultMode ? (batchResult?.student_id || '-') : (isDocumentMode ? (document?.student_id || '-') : (metadata?.student_id || submission?.student?.student_id || '-'))}
              </Descriptions.Item>
              <Descriptions.Item label="课程名称">
                {isBatchResultMode ? (batchResult?.course_name || '-') : (isDocumentMode ? (document?.course_name || '-') : (metadata?.course_name || submission?.assignment?.course_name || '-'))}
              </Descriptions.Item>
              {!isDocumentMode && !isBatchResultMode && (
                <>
                  <Descriptions.Item label="作业标题">
                    {metadata?.assignment_title || submission?.assignment?.title || '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label="提交时间">
                    {latestVersion?.submitted_at ? new Date(latestVersion.submitted_at).toLocaleString() : '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label="版本">v{submission?.current_version}</Descriptions.Item>
                </>
              )}
              {isDocumentMode && (
                <>
                  <Descriptions.Item label="文档标题">
                    {document?.title || document?.filename || '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label="页数">
                    {document?.page_count || '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label="字数">
                    {document?.word_count ? document.word_count.toLocaleString() : '-'}
                  </Descriptions.Item>
                </>
              )}
              {metadata?.document_title && (
                <Descriptions.Item label="文档标题">
                  {metadata.document_title}
                </Descriptions.Item>
              )}
            </Descriptions>
          </Card>

          {sections.length > 0 && (
            <Card
              title={
                <Space>
                  <FileTextOutlined />
                  <span>文档章节内容（大模型智能匹配）</span>
                  <Tag color="blue">{sections.length} 个章节</Tag>
                </Space>
              }
              style={{ marginBottom: 16 }}
            >
              <Collapse
                defaultActiveKey={sections.map((_, index) => index.toString())}
                items={sections.map((section, index) => ({
                  key: index.toString(),
                  label: (
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <span style={{ fontWeight: 'bold' }}>{section.name || section.key}</span>
                      <Tag color="blue">{section.content_length || 0} 字</Tag>
                    </div>
                  ),
                  children: (
                    <div style={{
                      padding: '12px',
                      backgroundColor: '#fafafa',
                      borderRadius: '4px',
                      maxHeight: '500px',
                      overflowY: 'auto',
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-word',
                      lineHeight: '1.8'
                    }}>
                      {section.content || section.preview || '暂无内容'}
                    </div>
                  )
                }))}
              />
            </Card>
          )}

          {!isDocumentMode && (
            <Card
              title={
                <Space>
                  <FileSearchOutlined />
                  <span>查重检测</span>
                </Space>
              }
              style={{ marginBottom: 16 }}
              extra={
                <Button
                  type="link"
                  icon={<ReloadOutlined />}
                  size="small"
                  onClick={handleCheckSimilarity}
                  loading={similarityLoading}
                >
                  重新查重
                </Button>
              }
            >
            <Space direction="vertical" style={{ width: '100%' }}>
              <Space>
                <span>查重范围：全部提交</span>
                <Button
                  type="primary"
                  size="small"
                  icon={<FileSearchOutlined />}
                  onClick={handleCheckSimilarity}
                  loading={similarityLoading}
                >
                  开始查重
                </Button>
              </Space>

              {similarityResult ? (
                <div>
                  <Alert
                    message={`已对比 ${similarityResult.total_compared} 份提交`}
                    type="info"
                    style={{ marginBottom: 12 }}
                  />
                  
                  {similarityResult.results && similarityResult.results.length > 0 ? (
                    <div>
                      <Divider orientation="left" style={{ margin: '12px 0' }}>
                        相似度结果
                      </Divider>
                      <List
                        size="small"
                        dataSource={similarityResult.results.slice(0, 5)}
                        renderItem={(item, index) => {
                          const similarityPercent = Math.round((item.similarity || 0) * 100) // 转换为百分比并取整
                          const status = similarityPercent >= 80 ? 'error' : similarityPercent >= 50 ? 'warning' : 'success'
                          return (
                            <List.Item>
                              <div style={{ width: '100%' }}>
                                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                                  <span>
                                    <Tag color={status}>相似度 {similarityPercent}%</Tag>
                                    {item.student_name} ({item.student_id || '未知学号'})
                                  </span>
                                </div>
                                <Progress
                                  percent={similarityPercent}
                                  status={status}
                                  size="small"
                                  showInfo={false}
                                />
                                {item.similar_segments && item.similar_segments.length > 0 && (
                                  <div style={{ marginTop: 8, fontSize: '12px', color: '#666' }}>
                                    <Collapse size="small" ghost>
                                      <Collapse.Panel header={`查看 ${item.similar_segments.length} 个相似片段`} key="segments">
                                        {item.similar_segments.map((segment, segIndex) => (
                                          <div key={segIndex} style={{ marginBottom: 8, padding: 8, backgroundColor: '#f5f5f5', borderRadius: 4 }}>
                                            <div style={{ marginBottom: 4 }}>
                                              <strong>相似度：{segment.similarity}%</strong>
                                            </div>
                                            <div style={{ fontSize: '11px', color: '#999' }}>
                                              <div><strong>当前文档：</strong>{segment.text1_segment.substring(0, 100)}...</div>
                                              <div style={{ marginTop: 4 }}><strong>对比文档：</strong>{segment.text2_segment.substring(0, 100)}...</div>
                                            </div>
                                          </div>
                                        ))}
                                      </Collapse.Panel>
                                    </Collapse>
                                  </div>
                                )}
                              </div>
                            </List.Item>
                          )
                        }}
                      />
                    </div>
                  ) : (
                    <Alert message="未发现相似内容" type="success" />
                  )}
                </div>
              ) : (
                <Alert
                  message="暂无查重结果"
                  description='点击"开始查重"按钮进行查重检测'
                  type="info"
                />
              )}
            </Space>
          </Card>
          )}

          {aiResult && (
            <Card 
              title={
                <Space>
                  <span>AI批改结果</span>
                  {aiResult.confidence_score && (
                    <Tag color={aiResult.confidence_score > 0.8 ? 'green' : 'orange'}>
                      置信度: {(aiResult.confidence_score * 100).toFixed(1)}%
                    </Tag>
                  )}
                </Space>
              }
              style={{ marginBottom: 16 }}
            >
              <Collapse defaultActiveKey={['0']}>
                {Object.keys(aiResult.ai_analysis?.sections || {}).map((sectionType, index) => {
                  const section = aiResult.ai_analysis.sections[sectionType]
                  
                  // 标题以 section_type（章节维度）为主，避免 rule.name 批量为「评分规则」时无法区分
                  const rule = gradingRules.find(r => r.section_type === sectionType)
                  const sectionName = ruleDisplayLabel(rule, sectionType)
                  const maxScore = section.max_score || rule?.max_score || 10
                  const gradingFailed = !!section.grading_failed
                  const deduction = section.score_deduction || 0
                  return (
                    <Panel
                      header={
                        <AISectionPanelHeader
                          form={form}
                          sectionType={sectionType}
                          sectionName={sectionName}
                          maxScore={maxScore}
                          gradingFailed={gradingFailed}
                          deduction={deduction}
                        />
                      }
                      key={index}
                    >
                      <div style={{ marginBottom: 12 }}>
                        <div style={{ marginBottom: 8 }}>
                          <strong style={{ color: '#ff4d4f' }}>扣分原因：</strong>
                          <div style={{ marginTop: 4, padding: 8, backgroundColor: '#fff2f0', borderRadius: 4 }}>
                            {section.reason || '无'}
                          </div>
                        </div>
                        <div>
                          <strong style={{ color: '#1890ff' }}>改进建议：</strong>
                          <div style={{ marginTop: 4, padding: 8, backgroundColor: '#e6f7ff', borderRadius: 4 }}>
                            {section.suggestion || '无'}
                          </div>
                        </div>
                        {Array.isArray(section.details) && section.details.length > 0 && (
                          <div style={{ marginTop: 8 }}>
                            <strong>分项扣分：</strong>
                            <ul style={{ marginTop: 4, paddingLeft: 20 }}>
                              {section.details.map((d, idx) => (
                                <li key={idx} style={{ fontSize: '12px', color: '#666' }}>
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
                                <li key={idx} style={{ fontSize: '12px', color: '#666' }}>{example}</li>
                              ))}
                            </ul>
                          </div>
                        )}
                      </div>
                    </Panel>
                  )
                })}
              </Collapse>
            </Card>
          )}
          
          {gradingStatus === 'grading' && !aiResult && (
            <Card title="批改状态" style={{ marginBottom: 16 }}>
              <Alert
                message="正在自动批改中..."
                description="AI正在分析文档内容，请稍候。批改完成后会自动更新结果。"
                type="info"
                icon={<ReloadOutlined spin />}
                showIcon
              />
            </Card>
          )}

          <Card title="教师批改">
            <Form 
              form={form} 
              onFinish={handleSubmit} 
              layout="vertical"
              onValuesChange={(changedValues, allValues) => {
                if (gradingRules.length > 0) {
                  const total = sumWeightedScoresFromRules(allValues, gradingRules)
                  setTotalScore(total)
                  const previewEl = document.getElementById('total-score-preview')
                  if (previewEl) {
                    previewEl.textContent = total.toFixed(2)
                  }
                }
              }}
            >
              {(() => {
                const getAiScore = (sectionType) => {
                  if (!aiResult?.ai_analysis?.sections?.[sectionType]) return null
                  const section = aiResult.ai_analysis.sections[sectionType]
                  const maxScore = section.max_score || 10
                  if (section.grading_failed) return 0
                  const deduction = section.score_deduction || 0
                  return Math.max(0, maxScore - deduction)
                }
                
                const getAiComment = (sectionType) => {
                  if (!aiResult?.ai_analysis?.sections?.[sectionType]) return null
                  const section = aiResult.ai_analysis.sections[sectionType]
                  return section.suggestion || section.reason || ''
                }
                
                // 根据规则动态生成评分项
                if (gradingRules.length > 0) {
                  return gradingRules.map(rule => {
                    const sectionType = rule.section_type
                    const maxScore = rule.max_score || 10.0
                    const aiScore = getAiScore(sectionType)
                    const aiComment = getAiComment(sectionType)
                    const aiStored = aiSuggestionForDisplay(manualScoresCache[sectionType])
                    const aiHint = aiStored || aiComment
                    
                    return (
                      <div key={rule.id} style={{ marginBottom: 16, padding: 12, border: '1px solid #f0f0f0', borderRadius: 4 }}>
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
                          <InputNumber 
                            min={0} 
                            max={maxScore} 
                            step={0.1} 
                            style={{ width: '100%' }}
                            precision={1}
                          />
                        </Form.Item>
                        
                        {aiHint ? (
                          <div style={{ fontSize: 12, color: '#666', marginBottom: 8, padding: 8, background: '#fafafa', borderRadius: 4 }}>
                            <strong>AI 改进建议：</strong>
                            <span style={{ marginLeft: 6 }}>{aiHint}</span>
                          </div>
                        ) : null}
                        
                        <Form.Item 
                          name={`comment_${sectionType}`} 
                          label={`${ruleDisplayLabel(rule, sectionType)} - 教师评语`}
                        >
                          <TextArea 
                            rows={3} 
                            placeholder={`教师评语（与上方 AI 建议区分）`}
                          />
                        </Form.Item>
                        
                        {rule.description && (
                          <div style={{ fontSize: '12px', color: '#999', marginTop: -8, marginBottom: 8 }}>
                            {rule.description}
                          </div>
                        )}
                      </div>
                    )
                  })
                } else {
                  // 如果没有规则，显示提示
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
              
              {/* 显示总分预览 */}
              {gradingRules.length > 0 && (
                <Form.Item label="总分预览">
                  <div style={{ padding: '12px', backgroundColor: '#f5f5f5', borderRadius: 4 }}>
                    <div style={{ fontSize: '18px', fontWeight: 'bold', color: '#1890ff' }}>
                      总分: {totalScore.toFixed(2)} 分
                    </div>
                    <div style={{ fontSize: '12px', color: '#999', marginTop: 4 }}>
                      （各章节得分 × 对应权重 之和，与自动批改一致）
                    </div>
                  </div>
                </Form.Item>
              )}
              
              <Form.Item name="overall_comment" label="总体评语" initialValue={isDocumentMode ? (aiResult?.grading_result?.improvement_suggestions || '') : (submission?.grading_result?.overall_comment || '')}>
                <TextArea
                  rows={4}
                  placeholder="输入总体评语"
                />
              </Form.Item>
              <Form.Item>
                <Space>
                  {gradingStatus !== 'grading' && (
                    <Button 
                      type="primary" 
                      onClick={handleAutoGrade}
                      icon={<ReloadOutlined />}
                    >
                      {aiResult || submission?.grading_result ? '重新自动批改' : '开始自动批改'}
                    </Button>
                  )}
                  <Button type="primary" htmlType="submit">
                    保存批改
                  </Button>
                  {(submission?.grading_result || (isDocumentMode && aiResult)) && (
                    <Button 
                      onClick={handleExportPDF}
                      icon={<FileTextOutlined />}
                    >
                      导出PDF
                    </Button>
                  )}
                </Space>
              </Form.Item>
            </Form>
          </Card>
        </Col>
      </Row>
      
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

