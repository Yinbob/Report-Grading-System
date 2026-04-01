import React, { useState, useEffect } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Card, Row, Col, Form, InputNumber, Input, Button, Collapse, message, Space, Tag, Descriptions, Alert, Divider } from 'antd'
import { ArrowLeftOutlined, SaveOutlined } from '@ant-design/icons'
import api, { getErrorMessage } from '../../services/api'
import { ruleDisplayLabel } from '../../utils/gradingRuleDisplay'

const { Panel } = Collapse
const { TextArea } = Input

function initialTeacherCommentField(scoreInfo) {
  if (!scoreInfo || typeof scoreInfo !== 'object') return ''
  if (scoreInfo.teacher_comment != null && String(scoreInfo.teacher_comment).trim() !== '') {
    return scoreInfo.teacher_comment
  }
  if (scoreInfo.ai_suggestion != null && String(scoreInfo.ai_suggestion).trim() !== '') return ''
  return ''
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

const BatchGradingWorkspace = () => {
  const { id } = useParams()
  const navigate = useNavigate()
  const [batchResult, setBatchResult] = useState(null)
  const [loading, setLoading] = useState(true)
  const [form] = Form.useForm()
  const [gradingRules, setGradingRules] = useState([])
  const [totalScore, setTotalScore] = useState(0)
  const [previewHtml, setPreviewHtml] = useState('')

  useEffect(() => {
    loadData()
  }, [id])

  useEffect(() => {
    if (batchResult) {
      loadGradingRules()
    }
  }, [batchResult])

  useEffect(() => {
    if (gradingRules.length > 0 && batchResult) {
      const vals = form.getFieldsValue()
      setTotalScore(sumWeightedScoresFromRules(vals, gradingRules))
    }
  }, [gradingRules, batchResult])

  const loadGradingRules = async () => {
    try {
      // 如果有课程名称，使用课程名称过滤规则
      const params = { is_active: true }
      if (batchResult?.course_name) {
        params.course_name = batchResult.course_name
      }
      const response = await api.get('/grading-rules', { params })
      setGradingRules(Array.isArray(response.data) ? response.data : [])
    } catch (error) {
      console.error('Failed to load grading rules:', error)
      // 如果按课程名称查询失败，尝试查询所有启用的规则
      try {
        const response = await api.get('/grading-rules', { params: { is_active: true } })
        setGradingRules(Array.isArray(response.data) ? response.data : [])
      } catch (e) {
        setGradingRules([])
      }
    }
  }

  const loadData = async () => {
    try {
      setLoading(true)
      const [resultRes] = await Promise.all([
        api.get(`/grading/batch-results/${id}`)
      ])

      const result = resultRes.data
      setBatchResult(result)

      // 解析AI分析结果
      let aiAnalysis = null
      if (result.ai_analysis_json) {
        try {
          aiAnalysis = JSON.parse(result.ai_analysis_json)
        } catch (e) {
          console.error('解析AI分析结果失败:', e)
        }
      }

      // 解析手动评分结果
      const initialValues = {}
      if (result.manual_scores_json) {
        try {
          const manualScores = JSON.parse(result.manual_scores_json)
          Object.keys(manualScores).forEach(sectionType => {
            const scoreData = manualScores[sectionType]
            initialValues[`score_${sectionType}`] = scoreData.score || 0
            initialValues[`comment_${sectionType}`] = initialTeacherCommentField(scoreData)
          })
        } catch (e) {
          console.error('解析手动评分结果失败:', e)
        }
      } else if (aiAnalysis && aiAnalysis.sections) {
        // 如果没有手动评分，使用AI建议
        Object.keys(aiAnalysis.sections).forEach(sectionType => {
          const section = aiAnalysis.sections[sectionType]
          const maxScore = gradingRules.find(r => r.section_type === sectionType)?.max_score || 10
          const deduction = section.score_deduction || 0
          initialValues[`score_${sectionType}`] = Math.max(0, maxScore - deduction)
          initialValues[`comment_${sectionType}`] = section.suggestion || ''
        })
      }

      initialValues.overall_comment = result.overall_comment || ''
      form.setFieldsValue(initialValues)

      setTimeout(() => {
        const vals = form.getFieldsValue()
        if (gradingRules.length > 0) {
          setTotalScore(sumWeightedScoresFromRules(vals, gradingRules))
        }
      }, 100)

      // 加载文档预览
      if (result.file_path) {
        try {
          // 这里需要根据file_path生成预览，可以复用现有的预览逻辑
          // 暂时跳过，后续可以添加
        } catch (error) {
          console.error('加载预览失败:', error)
        }
      }
    } catch (error) {
      console.error('加载数据失败:', error)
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

  const handleSave = async () => {
    try {
      const values = await form.validateFields()
      
      // 构建评分数据
      const scores = {}
      gradingRules.forEach(rule => {
        const sectionType = rule.section_type
        const scoreKey = `score_${sectionType}`
        const commentKey = `comment_${sectionType}`
        const score = parseFloat(values[scoreKey]) || 0
        const comment = values[commentKey] || ''
        
        scores[sectionType] = {
          score: score,
          comment: comment,
          teacher_comment: comment,
          max_score: rule.max_score,
          rule_id: rule.id,
          weight: 1.0
        }
      })

      await api.post(`/grading/batch-results/${id}/manual-grade`, {
        scores: scores,
        overall_comment: values.overall_comment || ''
      })

      message.success('保存成功')
      loadData()
    } catch (error) {
      console.error('保存失败:', error)
      message.error('保存失败：' + getErrorMessage(error))
    }
  }

  // 监听分数变化，自动计算总分
  useEffect(() => {
    const subscription = form.getFieldsValue()
    const updateTotal = () => {
      if (gradingRules.length > 0) {
        const vals = form.getFieldsValue()
        setTotalScore(sumWeightedScoresFromRules(vals, gradingRules))
      }
    }

    // 监听表单值变化
    const timer = setInterval(updateTotal, 500)
    return () => clearInterval(timer)
  }, [form, gradingRules])

  if (loading) {
    return <div>加载中...</div>
  }

  if (!batchResult) {
    return <div>批改结果不存在</div>
  }

  // 解析AI分析结果
  let aiAnalysis = null
  if (batchResult.ai_analysis_json) {
    try {
      aiAnalysis = JSON.parse(batchResult.ai_analysis_json)
    } catch (e) {
      console.error('解析AI分析结果失败:', e)
    }
  }

  return (
    <div>
      <Card>
        <Space style={{ marginBottom: 16 }}>
          <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/teacher/grading')}>
            返回
          </Button>
          <Button type="primary" icon={<SaveOutlined />} onClick={handleSave}>
            保存批改结果
          </Button>
        </Space>

        <Descriptions title="文件信息" bordered style={{ marginBottom: 16 }}>
          <Descriptions.Item label="文件名">{batchResult.filename}</Descriptions.Item>
          <Descriptions.Item label="学生姓名">{batchResult.student_name || '-'}</Descriptions.Item>
          <Descriptions.Item label="学号">{batchResult.student_id || '-'}</Descriptions.Item>
          <Descriptions.Item label="课程">{batchResult.course_name || '-'}</Descriptions.Item>
          <Descriptions.Item label="当前总分">
            <strong style={{ fontSize: '18px', color: '#1890ff' }}>{totalScore.toFixed(2)}</strong>
          </Descriptions.Item>
          <Descriptions.Item label="批改时间">
            {batchResult.created_at ? new Date(batchResult.created_at).toLocaleString() : '-'}
          </Descriptions.Item>
        </Descriptions>
      </Card>

      <Form form={form} layout="vertical">
        <Card title="评分详情" style={{ marginTop: 16 }}>
          {gradingRules.length === 0 ? (
            <Alert message="未找到评分规则，请先配置评分规则" type="warning" />
          ) : (
            <>
              {gradingRules.map(rule => {
                const sectionType = rule.section_type
                return (
                  <Card key={rule.id} size="small" style={{ marginBottom: 16 }}>
                    <Row gutter={16}>
                      <Col span={4}>
                        <Form.Item
                          label="评分"
                          name={`score_${sectionType}`}
                          rules={[
                            { required: true, message: '请输入分数' },
                            { type: 'number', min: 0, max: rule.max_score, message: `分数范围：0-${rule.max_score}` }
                          ]}
                        >
                          <InputNumber
                            min={0}
                            max={rule.max_score}
                            step={0.1}
                            style={{ width: '100%' }}
                            placeholder={`0-${rule.max_score}`}
                          />
                        </Form.Item>
                      </Col>
                      <Col span={20}>
                        <Form.Item
                          label={`${ruleDisplayLabel(rule, sectionType)}（满分：${rule.max_score}分）`}
                          name={`comment_${sectionType}`}
                        >
                          <TextArea
                            rows={3}
                            placeholder="请输入详细评语"
                          />
                        </Form.Item>
                      </Col>
                    </Row>
                  </Card>
                )
              })}

              <Divider />

              <Form.Item
                label="总体评语"
                name="overall_comment"
              >
                <TextArea
                  rows={4}
                  placeholder="请输入总体评语"
                />
              </Form.Item>
            </>
          )}
        </Card>

        {aiAnalysis && aiAnalysis.matched_sections && (
          <Card title="文档章节内容（大模型智能匹配）" style={{ marginTop: 16 }}>
            <Collapse>
              {Object.keys(aiAnalysis.matched_sections).map(docSectionName => {
                const content = aiAnalysis.matched_sections[docSectionName]
                // 查找这个文档章节对应的规则章节（用于显示规则信息）
                const ruleSection = aiAnalysis.section_mapping ?
                  aiAnalysis.section_mapping[docSectionName] : null
                const rule = ruleSection ? gradingRules.find(r => r.section_type === ruleSection) : null
                // 查找对应的评分结果
                const gradingResult = ruleSection && aiAnalysis.sections ? aiAnalysis.sections[ruleSection] : null

                return (
                  <Panel
                    key={docSectionName}
                    header={
                      <Space>
                        <span>{docSectionName}</span>
                        {rule && <span style={{color: '#666'}}>→ {ruleDisplayLabel(rule, ruleSection)}</span>}
                        {gradingResult && (
                          <Tag color={gradingResult.score_deduction > 0 ? 'orange' : 'green'}>
                            扣分: {gradingResult.score_deduction || 0}
                          </Tag>
                        )}
                      </Space>
                    }
                  >
                    <div>
                      <div style={{marginBottom: 12, padding: 12, backgroundColor: '#f5f5f5', borderRadius: 4}}>
                        <p style={{margin: 0, whiteSpace: 'pre-wrap', fontSize: '14px', lineHeight: '1.6'}}>
                          {content || '暂无内容'}
                        </p>
                      </div>
                      {gradingResult && (
                        <div>
                          <p><strong>扣分原因：</strong>{gradingResult.reason || '无'}</p>
                          <p><strong>改进建议：</strong>{gradingResult.suggestion || '无'}</p>
                        </div>
                      )}
                    </div>
                  </Panel>
                )
              })}
            </Collapse>
          </Card>
        )}

        {aiAnalysis && aiAnalysis.sections && !aiAnalysis.matched_sections && (
          <Card title="AI批改建议" style={{ marginTop: 16 }}>
            <Collapse>
              {Object.keys(aiAnalysis.sections).map(sectionType => {
                const section = aiAnalysis.sections[sectionType]
                const rule = gradingRules.find(r => r.section_type === sectionType)
                return (
                  <Panel
                    key={sectionType}
                    header={
                      <Space>
                        <span>{ruleDisplayLabel(rule, sectionType)}</span>
                        <Tag color={section.score_deduction > 0 ? 'orange' : 'green'}>
                          扣分: {section.score_deduction || 0}
                        </Tag>
                      </Space>
                    }
                  >
                    <div>
                      <p><strong>扣分原因：</strong>{section.reason || '无'}</p>
                      <p><strong>改进建议：</strong>{section.suggestion || '无'}</p>
                    </div>
                  </Panel>
                )
              })}
            </Collapse>
          </Card>
        )}
      </Form>
    </div>
  )
}

export default BatchGradingWorkspace

