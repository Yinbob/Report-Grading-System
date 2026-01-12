import React, { useState, useEffect } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Card, Table, Tag, Button, Descriptions, Collapse, Row, Col, Tabs } from 'antd'
import { ArrowLeftOutlined, DownloadOutlined } from '@ant-design/icons'
import api from '../../services/api'
import dayjs from 'dayjs'
import { message } from 'antd'

const { Panel } = Collapse
const { TabPane } = Tabs

const GradingResult = () => {
  const { id } = useParams()
  const navigate = useNavigate()
  const [result, setResult] = useState(null)
  const [loading, setLoading] = useState(true)
  const [submissionId, setSubmissionId] = useState(null)
  const [previewHtml, setPreviewHtml] = useState('')
  const [submission, setSubmission] = useState(null)

  useEffect(() => {
    // 从URL参数获取submission_id，如果没有则使用id
    const params = new URLSearchParams(window.location.search)
    const sid = params.get('submission_id') || id
    setSubmissionId(sid)
    loadResult(sid)
  }, [id])

  const loadResult = async (sid) => {
    try {
      const [resultRes, submissionRes] = await Promise.all([
        api.get(`/grading/submissions/${sid}/result`),
        api.get(`/submissions/${sid}`).catch(() => ({ data: null }))
      ])
      setResult(resultRes.data)
      setSubmission(submissionRes.data)
      
      // 加载文档预览
      if (submissionRes.data?.versions && submissionRes.data.versions.length > 0) {
        const latestVersion = submissionRes.data.versions[submissionRes.data.versions.length - 1]
        try {
          const previewRes = await api.get(`/document/submissions/${latestVersion.id}/preview`, {
            responseType: 'text'
          })
          setPreviewHtml(previewRes.data)
        } catch (error) {
          console.error('Failed to load preview:', error)
        }
      }
    } catch (error) {
      console.error('Failed to load result:', error)
    } finally {
      setLoading(false)
    }
  }

  if (loading) {
    return <div>加载中...</div>
  }

  if (!result) {
    return <div>暂无批改结果</div>
  }

  const scoreColumns = [
    {
      title: '评分指标',
      dataIndex: 'name',
      key: 'name',
    },
    {
      title: '得分',
      dataIndex: 'score',
      key: 'score',
      render: (score, record) => (
        <span>
          <strong style={{ fontSize: '16px', color: '#1890ff' }}>{score}</strong>
          {' / '}
          <span style={{ color: '#999' }}>{record.maxScore}</span>
        </span>
      ),
    },
    {
      title: '评语',
      dataIndex: 'comment',
      key: 'comment',
    },
  ]

  const scoreData = [
    { key: '1', name: '专业术语', score: result.score_terminology, maxScore: 10, comment: '' },
    { key: '2', name: '发展历史', score: result.score_history, maxScore: 10, comment: '' },
    { key: '3', name: '理论介绍', score: result.score_theory, maxScore: 10, comment: '' },
    { key: '4', name: '应用案例', score: result.score_application, maxScore: 10, comment: '' },
    { key: '5', name: '未来趋势', score: result.score_trends, maxScore: 10, comment: '' },
    { key: '6', name: '参考文献', score: result.score_references, maxScore: 10, comment: '' },
    { key: '7', name: '结构规范', score: result.score_structure, maxScore: 10, comment: '' },
    { key: '8', name: '语言表达', score: result.score_language, maxScore: 10, comment: '' },
  ]

  // 按章节组织改进建议
  const getImprovementSuggestionsBySection = () => {
    if (!result?.improvement_suggestions) return []
    
    const suggestions = result.improvement_suggestions.split('\n\n')
    const sectionSuggestions = {}
    
    suggestions.forEach(suggestion => {
      const lines = suggestion.split(':')
      if (lines.length >= 2) {
        const sectionName = lines[0].trim()
        const content = lines.slice(1).join(':').trim()
        if (!sectionSuggestions[sectionName]) {
          sectionSuggestions[sectionName] = []
        }
        sectionSuggestions[sectionName].push(content)
      }
    })
    
    return sectionSuggestions
  }

  const sectionSuggestions = getImprovementSuggestionsBySection()

  return (
    <div>
      <Button
        icon={<ArrowLeftOutlined />}
        onClick={() => navigate(`/student/assignments/${id}`)}
        style={{ marginBottom: 16 }}
      >
        返回
      </Button>

      <Row gutter={16}>
        <Col span={14}>
          <Card title="报告原文" style={{ marginBottom: 16 }}>
            {previewHtml ? (
              <iframe
                srcDoc={previewHtml}
                style={{ width: '100%', height: '600px', border: 'none' }}
                title="文档预览"
              />
            ) : (
              <div>文档预览加载中...</div>
            )}
          </Card>
        </Col>
        <Col span={10}>
          <Card title="批改结果" style={{ marginBottom: 16 }}>
            <Descriptions column={1} size="small">
              <Descriptions.Item label="总分">
                <span style={{ fontSize: '24px', fontWeight: 'bold', color: '#1890ff' }}>
                  {result.total_score}
                </span>
                <span style={{ fontSize: '16px', color: '#999', marginLeft: 8 }}>/ 80</span>
              </Descriptions.Item>
              <Descriptions.Item label="批改时间">
                {result.published_at ? dayjs(result.published_at).format('YYYY-MM-DD HH:mm:ss') : '-'}
              </Descriptions.Item>
              {result.confidence_score && (
                <Descriptions.Item label="AI置信度">
                  <Tag color={result.confidence_score > 0.8 ? 'green' : 'orange'}>
                    {(result.confidence_score * 100).toFixed(1)}%
                  </Tag>
                </Descriptions.Item>
              )}
            </Descriptions>
          </Card>

          <Card title="详细评分" style={{ marginBottom: 16 }}>
        <Table
          columns={scoreColumns}
          dataSource={scoreData}
          pagination={false}
          summary={(pageData) => {
            return (
              <Table.Summary fixed>
                <Table.Summary.Row>
                  <Table.Summary.Cell index={0}>
                    <strong>总分</strong>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={1}>
                    <strong style={{ fontSize: '20px', color: '#1890ff' }}>
                      {result.total_score}
                    </strong>
                    {' / 80'}
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={2} />
                </Table.Summary.Row>
              </Table.Summary>
            )
          }}
        />
      </Card>

      {result.overall_comment && (
        <Card title="总体评语" style={{ marginBottom: 16 }}>
          <div style={{ whiteSpace: 'pre-wrap' }}>{result.overall_comment}</div>
        </Card>
      )}

          {Object.keys(sectionSuggestions).length > 0 ? (
            <Card title="改进建议（按章节）" style={{ marginBottom: 16 }}>
              <Collapse>
                {Object.entries(sectionSuggestions).map(([sectionName, suggestions], index) => (
                  <Panel header={sectionName} key={index}>
                    {suggestions.map((suggestion, idx) => (
                      <div key={idx} style={{ marginBottom: 8 }}>
                        {suggestion}
                      </div>
                    ))}
                  </Panel>
                ))}
              </Collapse>
            </Card>
          ) : result.improvement_suggestions && (
            <Card title="改进建议" style={{ marginBottom: 16 }}>
              <div style={{ whiteSpace: 'pre-wrap' }}>{result.improvement_suggestions}</div>
            </Card>
          )}

          <div style={{ marginTop: 16 }}>
            <Button
              icon={<DownloadOutlined />}
              type="primary"
              onClick={async () => {
                try {
                  const sid = submissionId || id
                  const response = await api.get(`/grading/submissions/${sid}/export-pdf`, {
                    responseType: 'blob'
                  })
                  const url = window.URL.createObjectURL(new Blob([response.data]))
                  const link = document.createElement('a')
                  link.href = url
                  link.setAttribute('download', `grading_report_${id}.pdf`)
                  document.body.appendChild(link)
                  link.click()
                  link.remove()
                  message.success('下载成功')
                } catch (error) {
                  message.error('下载失败')
                }
              }}
            >
              下载批改报告
            </Button>
          </div>
        </Col>
      </Row>
    </div>
  )
}

export default GradingResult

