import React, { useState, useEffect } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Card, Row, Col, Form, InputNumber, Input, Button, Collapse, message, Space, Tag, Descriptions, Modal, List, Select, Table, Alert, Progress, Divider } from 'antd'
import { ArrowLeftOutlined, CheckOutlined, CloseOutlined, EditOutlined, SearchOutlined, ReloadOutlined, FileSearchOutlined, FileTextOutlined } from '@ant-design/icons'
import api from '../../services/api'

const { Panel } = Collapse
const { TextArea } = Input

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
  const [commentLibrary, setCommentLibrary] = useState([])
  const [commentSearch, setCommentSearch] = useState('')
  const [commentCategory, setCommentCategory] = useState(null)
  const [commentModalVisible, setCommentModalVisible] = useState(false)
  const [sections, setSections] = useState([])
  const [similarityResult, setSimilarityResult] = useState(null)
  const [similarityLoading, setSimilarityLoading] = useState(false)
  const [similarityCheckScope, setSimilarityCheckScope] = useState('assignment')
  const [gradingStatus, setGradingStatus] = useState(null) // 'idle', 'grading', 'completed'
  const [pollingInterval, setPollingInterval] = useState(null)
  const [gradingRules, setGradingRules] = useState([]) // 动态评分规则
  const [totalScore, setTotalScore] = useState(0) // 总分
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
    loadCommentLibrary()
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
      
      // 加载评分规则
      await loadGradingRules()
      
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
          Object.keys(manualScores).forEach(sectionType => {
            const scoreData = manualScores[sectionType]
            initialValues[`score_${sectionType}`] = scoreData.score || 0
            initialValues[`comment_${sectionType}`] = scoreData.comment || ''
          })
        } catch (e) {
          console.error('解析手动评分结果失败:', e)
        }
      } else if (aiAnalysis && aiAnalysis.sections) {
        // 如果没有手动评分，使用AI建议
        gradingRules.forEach(rule => {
          const sectionType = rule.section_type
          if (aiAnalysis.sections[sectionType]) {
            const section = aiAnalysis.sections[sectionType]
            const maxScore = rule.max_score || 10
            const deduction = section.score_deduction || 0
            initialValues[`score_${sectionType}`] = Math.max(0, maxScore - deduction)
            initialValues[`comment_${sectionType}`] = section.suggestion || ''
          }
        })
      }
      
      initialValues.overall_comment = resultRes.data.overall_comment || ''
      form.setFieldsValue(initialValues)
      
      // 计算初始总分
      if (gradingRules.length > 0) {
        let total = 0
        gradingRules.forEach(rule => {
          const sectionType = rule.section_type
          const scoreKey = `score_${sectionType}`
          const score = parseFloat(initialValues[scoreKey]) || 0
          total += score
        })
        setTotalScore(total)
      }
      
      // 加载章节信息
      try {
        const sectionsRes = await api.get(`/document/batch-results/${batchResultId}/sections`)
        if (sectionsRes.data && sectionsRes.data.sections) {
          setSections(sectionsRes.data.sections)
        }
      } catch (error) {
        console.error('加载章节信息失败:', error)
        // 章节加载失败时不影响其他功能
      }

      // 加载文档预览
      try {
        const previewRes = await fetch(`/api/document/batch-results/${batchResultId}/preview`, {
          headers: {
            'Authorization': `Bearer ${localStorage.getItem('token')}`
          }
        })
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
        message.error('加载失败：' + (error.response?.data?.detail || error.message))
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
      
      // 加载评分规则
      await loadGradingRules()
      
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
            initialValues[`comment_${sectionType}`] = scoreInfo.comment || scoreInfo.suggestion || ''
          })
          
          initialValues.overall_comment = gradingResult.improvement_suggestions || ''
          form.setFieldsValue(initialValues)
          
          // 计算总分
          const total = Object.values(scores).reduce((sum, s) => sum + (s.score || 0), 0)
          setTotalScore(total)
        }
      } catch (error) {
        // 批改结果可能不存在，忽略错误
        console.log('未找到批改结果')
      }
      
      // 加载预览
      try {
        const previewRes = await fetch(`/api/document/teacher/${documentId}/preview`, {
          headers: {
            'Authorization': `Bearer ${sessionStorage.getItem('token')}`
          }
        })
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
      message.error('加载文档失败: ' + (error.response?.data?.detail || error.message))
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
    // 每3秒轮询一次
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
          message.success('自动批改完成')
        }
      } catch (error) {
        console.error('轮询批改状态失败:', error)
      }
    }, 3000)
    
    setPollingInterval(interval)
  }

  const loadCommentLibrary = async () => {
    try {
      const params = {}
      if (commentCategory) params.category = commentCategory
      if (commentSearch) params.search = commentSearch
      const response = await api.get('/comment-library', { params })
      setCommentLibrary(Array.isArray(response.data) ? response.data : [])
    } catch (error) {
      console.error('Failed to load comment library:', error)
    }
  }

  useEffect(() => {
    loadCommentLibrary()
  }, [commentCategory, commentSearch])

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
          const previewRes = await fetch(`/api/document/submissions/${latestVersion.id}/preview`, {
            headers: {
              'Authorization': `Bearer ${localStorage.getItem('token')}`
            }
          })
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
        
        // 优先使用manual_scores_json（动态评分结果）
        if (result.manual_scores_json) {
          try {
            const manualScores = JSON.parse(result.manual_scores_json)
            Object.keys(manualScores).forEach(sectionType => {
              const scoreInfo = manualScores[sectionType]
              initialValues[`score_${sectionType}`] = scoreInfo.score || 0
              initialValues[`comment_${sectionType}`] = scoreInfo.comment || ''
            })
          } catch (e) {
            console.error('解析manual_scores_json失败:', e)
          }
        }
        
        // 如果没有动态评分结果，使用旧的固定字段（向后兼容）
        if (Object.keys(initialValues).length === 0) {
          initialValues.score_terminology = result.score_terminology || 0
          initialValues.score_history = result.score_history || 0
          initialValues.score_theory = result.score_theory || 0
          initialValues.score_application = result.score_application || 0
          initialValues.score_trends = result.score_trends || 0
          initialValues.score_references = result.score_references || 0
          initialValues.score_structure = result.score_structure || 0
          initialValues.score_language = result.score_language || 0
        }
        
        initialValues.overall_comment = result.overall_comment || ''
      } else if (aiRes && aiRes.data) {
        // 使用AI建议设置初始值
        const aiAnalysis = aiRes.data.ai_analysis
        if (aiAnalysis && aiAnalysis.sections) {
          Object.keys(aiAnalysis.sections).forEach(sectionType => {
            const section = aiAnalysis.sections[sectionType]
            const maxScore = 10
            const deduction = section.score_deduction || 0
            initialValues[`score_${sectionType}`] = Math.max(0, maxScore - deduction)
            initialValues[`comment_${sectionType}`] = section.suggestion || ''
          })
        }
      }
      
      form.setFieldsValue(initialValues)
      
      // 计算初始总分（延迟执行，确保规则已加载）
      setTimeout(() => {
        if (gradingRules.length > 0) {
          let total = 0
          gradingRules.forEach(rule => {
            const sectionType = rule.section_type
            const scoreKey = `score_${sectionType}`
            const score = parseFloat(form.getFieldValue(scoreKey)) || 0
            total += score
          })
          setTotalScore(total)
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
      const errorMsg = error.response?.data?.detail || error.message || '未知错误'
      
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
    if (metadata) {
      metadataForm.setFieldsValue({
        student_id: metadata.student_id || '',
        student_name: metadata.student_name || '',
        course_name: metadata.course_name || '',
        assignment_title: metadata.assignment_title || '',
        document_title: metadata.document_title || '',
      })
    }
    setMetadataModalVisible(true)
  }
  
  const handleMetadataSubmit = async () => {
    try {
      const values = await metadataForm.validateFields()
      setMetadataLoading(true)
      
      const latestVersion = submission?.versions?.[submission.versions.length - 1]
      if (!latestVersion) {
        message.error('未找到提交版本')
        return
      }
      
      await api.put(`/submissions/versions/${latestVersion.id}/metadata`, values)
      message.success('元数据更新成功')
      setMetadataModalVisible(false)
      
      // Reload metadata
      const metadataRes = await api.get(`/submissions/versions/${latestVersion.id}/metadata`)
      setMetadata(metadataRes.data)
    } catch (error) {
      message.error('更新失败：' + (error.response?.data?.detail || '未知错误'))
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
            rule_id: rule.id
          }
        }
      })
      
      // 如果没有规则，使用旧的固定字段（向后兼容）
      if (Object.keys(scores).length === 0) {
        const legacyMapping = {
          'terminology': 'score_terminology',
          'history': 'score_history',
          'theory': 'score_theory',
          'application': 'score_application',
          'trends': 'score_trends',
          'references': 'score_references',
          'structure': 'score_structure',
          'language': 'score_language'
        }
        
        Object.keys(legacyMapping).forEach(key => {
          const valueKey = legacyMapping[key]
          if (values[valueKey] !== undefined) {
            scores[key] = {
              score: parseFloat(values[valueKey]) || 0,
              max_score: 10.0,
              comment: '',
              rule_id: null
            }
          }
        })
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
        // 文档模式：保存批改结果到文档metadata
        const totalScore = Object.values(scores).reduce((sum, s) => sum + (s.score || 0), 0)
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
      message.error('提交失败：' + (error.response?.data?.detail || '未知错误'))
    }
  }

  const handleAutoGrade = async () => {
    try {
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
      message.error('启动自动批改失败：' + (error.response?.data?.detail || '未知错误'))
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
          message.success('自动批改完成')
        }
      } catch (error) {
        console.error('轮询批改状态失败:', error)
      }
    }, 3000)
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
          message.success('自动批改完成')
        }
      } catch (error) {
        console.error('轮询批改状态失败:', error)
      }
    }, 3000)
    setPollingInterval(interval)
  }

  const handlePublish = async () => {
    if (isDocumentMode) {
      message.info('文档模式不支持发布功能')
      return
    }
    try {
      await api.post(`/grading/submissions/${id}/publish`)
      message.success('已发布给学生')
      navigate('/teacher/grading')
    } catch (error) {
      message.error('发布失败')
    }
  }

  const handleRequestRevision = async () => {
    if (isDocumentMode) {
      message.info('文档模式不支持修改请求功能')
      return
    }
    try {
      await api.post(`/grading/submissions/${id}/request-revision`)
      message.success('已要求学生修改')
      navigate('/teacher/grading')
    } catch (error) {
      message.error('操作失败')
    }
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
      message.error('导出失败：' + (error.response?.data?.detail || '未知错误'))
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
          params: { check_scope: similarityCheckScope }
        })
      } else {
        // 普通模式：使用提交查重API
        await api.post(`/similarity/submissions/${id}/check`, null, {
          params: { check_scope: similarityCheckScope }
        })
      }

      message.success('查重完成')
      await loadSimilarityResult()
    } catch (error) {
      message.error('查重失败：' + (error.response?.data?.detail || '未知错误'))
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
                  <span>文档章节内容</span>
                  <Tag color="blue">{sections.length} 个章节</Tag>
                </Space>
              } 
              style={{ marginBottom: 16 }}
            >
              <Collapse defaultActiveKey={sections.map((_, index) => index.toString())}>
                {sections.map((section, index) => (
                  <Panel
                    header={
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <span style={{ fontWeight: 'bold' }}>{section.name || section.key}</span>
                        <Tag color="blue">{section.content_length || 0} 字</Tag>
                      </div>
                    }
                    key={index.toString()}
                  >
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
                  </Panel>
                ))}
              </Collapse>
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
                <span>查重范围：</span>
                <Select
                  value={similarityCheckScope}
                  onChange={setSimilarityCheckScope}
                  style={{ width: 120 }}
                  size="small"
                >
                  <Select.Option value="assignment">同一作业</Select.Option>
                  <Select.Option value="course">同一课程</Select.Option>
                  <Select.Option value="all">全部提交</Select.Option>
                </Select>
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
                  
                  // 查找对应的规则以获取名称和满分
                  const rule = gradingRules.find(r => r.section_type === sectionType)
                  const sectionName = rule ? (rule.name || rule.section_type) : sectionType
                  const maxScore = section.max_score || rule?.max_score || 10
                  
                  const deduction = section.score_deduction || 0
                  const score = Math.max(0, maxScore - deduction)
                  
                  return (
                    <Panel
                      header={
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <span>{sectionName}</span>
                          <Space>
                            <Tag color={score >= maxScore * 0.8 ? 'green' : score >= maxScore * 0.6 ? 'orange' : 'red'}>
                              得分: {score.toFixed(1)} / {maxScore}
                            </Tag>
                            <span style={{ color: '#999', fontSize: '12px' }}>
                              扣{deduction.toFixed(1)}分
                            </span>
                          </Space>
                        </div>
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
                // 计算总分
                if (gradingRules.length > 0) {
                  let total = 0
                  gradingRules.forEach(rule => {
                    const sectionType = rule.section_type
                    const scoreKey = `score_${sectionType}`
                    const score = parseFloat(allValues[scoreKey]) || 0
                    total += score
                  })
                  setTotalScore(total)
                  // 更新显示
                  const previewEl = document.getElementById('total-score-preview')
                  if (previewEl) {
                    previewEl.textContent = total.toFixed(1)
                  }
                }
              }}
            >
              {(() => {
                const getAiScore = (sectionType) => {
                  if (!aiResult?.ai_analysis?.sections?.[sectionType]) return null
                  const section = aiResult.ai_analysis.sections[sectionType]
                  const maxScore = section.max_score || 10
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
                    
                    return (
                      <div key={rule.id} style={{ marginBottom: 16, padding: 12, border: '1px solid #f0f0f0', borderRadius: 4 }}>
                        <Form.Item 
                          name={`score_${sectionType}`} 
                          label={
                            <Space>
                              <span><strong>{rule.name || sectionType}</strong> ({maxScore}分)</span>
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
                          rules={[{ required: true, message: `请输入${rule.name || sectionType}的分数` }]}
                        >
                          <InputNumber 
                            min={0} 
                            max={maxScore} 
                            step={0.1} 
                            style={{ width: '100%' }}
                            precision={1}
                          />
                        </Form.Item>
                        
                        <Form.Item 
                          name={`comment_${sectionType}`} 
                          label={`${rule.name || sectionType} - 详细评语`}
                        >
                          <TextArea 
                            rows={3} 
                            placeholder={`请输入${rule.name || sectionType}的详细评语...`}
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
                      总分: {totalScore.toFixed(1)} 分
                    </div>
                    <div style={{ fontSize: '12px', color: '#999', marginTop: 4 }}>
                      （所有评分项相加）
                    </div>
                  </div>
                </Form.Item>
              )}
              
              <Form.Item name="overall_comment" label="总体评语" initialValue={isDocumentMode ? (aiResult?.grading_result?.improvement_suggestions || '') : (submission?.grading_result?.overall_comment || '')}>
                <div>
                  <div style={{ marginBottom: 8, display: 'flex', gap: 8 }}>
                    <Select
                      placeholder="选择分类"
                      style={{ width: 120 }}
                      allowClear
                      value={commentCategory}
                      onChange={setCommentCategory}
                    >
                      <Select.Option value="专业术语">专业术语</Select.Option>
                      <Select.Option value="发展历史">发展历史</Select.Option>
                      <Select.Option value="理论介绍">理论介绍</Select.Option>
                      <Select.Option value="应用案例">应用案例</Select.Option>
                      <Select.Option value="未来趋势">未来趋势</Select.Option>
                      <Select.Option value="参考文献">参考文献</Select.Option>
                      <Select.Option value="结构规范">结构规范</Select.Option>
                      <Select.Option value="语言表达">语言表达</Select.Option>
                      <Select.Option value="总体评语">总体评语</Select.Option>
                    </Select>
                    <Input
                      placeholder="搜索评语..."
                      prefix={<SearchOutlined />}
                      value={commentSearch}
                      onChange={(e) => setCommentSearch(e.target.value)}
                      style={{ flex: 1 }}
                    />
                    <Button onClick={() => setCommentModalVisible(true)}>管理评语库</Button>
                  </div>
                  <TextArea 
                    rows={4} 
                    placeholder="输入总体评语，或从评语库中选择..."
                    id="overall-comment-textarea"
                  />
                  {commentLibrary.length > 0 && (
                    <Card size="small" style={{ marginTop: 8, maxHeight: 200, overflow: 'auto' }}>
                      <List
                        size="small"
                        dataSource={commentLibrary.slice(0, 5)}
                        renderItem={(item) => (
                          <List.Item
                            style={{ cursor: 'pointer', padding: '4px 8px' }}
                            onClick={() => {
                              const textarea = document.getElementById('overall-comment-textarea')
                              if (textarea) {
                                const currentValue = form.getFieldValue('overall_comment') || ''
                                form.setFieldsValue({
                                  overall_comment: currentValue + (currentValue ? '\n' : '') + item.content
                                })
                                // 记录使用
                                api.post(`/comment-library/${item.id}/use`).catch(() => {})
                              }
                            }}
                          >
                            <div style={{ fontSize: '12px' }}>
                              <Tag size="small">{item.category}</Tag>
                              {item.content.length > 50 ? item.content.substring(0, 50) + '...' : item.content}
                            </div>
                          </List.Item>
                        )}
                      />
                    </Card>
                  )}
                </div>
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
                  {!isDocumentMode && (
                    <>
                      <Button onClick={handlePublish} type="primary" ghost>
                        发布给学生
                      </Button>
                      <Button onClick={handleRequestRevision}>
                        要求修改
                      </Button>
                    </>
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
          <Form.Item
            name="assignment_title"
            label="作业标题"
          >
            <Input placeholder="请输入作业标题" />
          </Form.Item>
          <Form.Item
            name="document_title"
            label="文档标题"
          >
            <Input placeholder="请输入文档标题（可选）" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="评语库管理"
        open={commentModalVisible}
        onCancel={() => {
          setCommentModalVisible(false)
        }}
        footer={null}
        width={800}
      >
        <CommentLibraryManager onClose={() => {
          setCommentModalVisible(false)
          loadCommentLibrary()
        }} />
      </Modal>
    </div>
  )
}

const CommentLibraryManager = ({ onClose }) => {
  const [comments, setComments] = useState([])
  const [loading, setLoading] = useState(true)
  const [modalVisible, setModalVisible] = useState(false)
  const [editingComment, setEditingComment] = useState(null)
  const [form] = Form.useForm()

  useEffect(() => {
    loadComments()
  }, [])

  const loadComments = async () => {
    try {
      const response = await api.get('/comment-library')
      setComments(Array.isArray(response.data) ? response.data : [])
    } catch (error) {
      console.error('Failed to load comments:', error)
    } finally {
      setLoading(false)
    }
  }

  const handleSubmit = async (values) => {
    try {
      if (editingComment) {
        await api.put(`/comment-library/${editingComment.id}`, values)
        message.success('更新成功')
      } else {
        await api.post('/comment-library', values)
        message.success('创建成功')
      }
      setModalVisible(false)
      setEditingComment(null)
      form.resetFields()
      loadComments()
    } catch (error) {
      message.error(editingComment ? '更新失败' : '创建失败')
    }
  }

  const handleDelete = async (id) => {
    try {
      await api.delete(`/comment-library/${id}`)
      message.success('删除成功')
      loadComments()
    } catch (error) {
      message.error('删除失败')
    }
  }

  const columns = [
    { title: '分类', dataIndex: 'category', key: 'category' },
    { title: '内容', dataIndex: 'content', key: 'content', ellipsis: true },
    { title: '使用次数', dataIndex: 'usage_count', key: 'usage_count' },
    {
      title: '操作',
      key: 'action',
      render: (_, record) => (
        <Space>
          <Button type="link" onClick={() => {
            setEditingComment(record)
            form.setFieldsValue(record)
            setModalVisible(true)
          }}>编辑</Button>
          <Button type="link" danger onClick={() => handleDelete(record.id)}>删除</Button>
        </Space>
      )
    }
  ]

  return (
    <div>
      <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between' }}>
        <Button type="primary" onClick={() => {
          setEditingComment(null)
          form.resetFields()
          setModalVisible(true)
        }}>添加评语</Button>
      </div>

      <Table
        columns={columns}
        dataSource={comments}
        loading={loading}
        rowKey="id"
        pagination={{ pageSize: 10 }}
      />

      <Modal
        title={editingComment ? "编辑评语" : "添加评语"}
        open={modalVisible}
        onCancel={() => {
          setModalVisible(false)
          setEditingComment(null)
          form.resetFields()
        }}
        onOk={() => form.submit()}
      >
        <Form form={form} onFinish={handleSubmit} layout="vertical">
          <Form.Item name="category" label="分类" rules={[{ required: true }]}>
            <Select>
              <Select.Option value="专业术语">专业术语</Select.Option>
              <Select.Option value="发展历史">发展历史</Select.Option>
              <Select.Option value="理论介绍">理论介绍</Select.Option>
              <Select.Option value="应用案例">应用案例</Select.Option>
              <Select.Option value="未来趋势">未来趋势</Select.Option>
              <Select.Option value="参考文献">参考文献</Select.Option>
              <Select.Option value="结构规范">结构规范</Select.Option>
              <Select.Option value="语言表达">语言表达</Select.Option>
              <Select.Option value="总体评语">总体评语</Select.Option>
            </Select>
          </Form.Item>
          <Form.Item name="content" label="内容" rules={[{ required: true }]}>
            <Input.TextArea rows={4} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}

export default GradingWorkspace



