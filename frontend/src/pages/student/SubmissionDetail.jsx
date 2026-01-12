import React, { useState, useEffect, useRef } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { Card, Upload, Button, message, Descriptions, Tag, Timeline, Tabs, Space, Row, Col, Statistic } from 'antd'
import { UploadOutlined, DownloadOutlined, ArrowLeftOutlined, EyeOutlined } from '@ant-design/icons'
import api from '../../services/api'
import dayjs from 'dayjs'

const { Countdown } = Statistic

const SubmissionDetail = () => {
  const { id } = useParams()
  const navigate = useNavigate()
  const [assignment, setAssignment] = useState(null)
  const [submission, setSubmission] = useState(null)
  const [loading, setLoading] = useState(true)
  const [previewHtml, setPreviewHtml] = useState('')
  const fileInputRef = useRef(null)

  useEffect(() => {
    loadData()
  }, [id])

  const loadData = async () => {
    try {
      setLoading(true)
      
      // 分别处理两个 API 调用，以便更好地处理错误
      let assignmentData = null
      let submissionData = null
      
      try {
        const assignmentRes = await api.get(`/assignments/${id}`)
        assignmentData = assignmentRes.data
        
        // 检查数据是否存在
        if (!assignmentData) {
          message.warning('作业不存在')
          setAssignment(null)
          setLoading(false)
          return
        }
      } catch (assignmentError) {
        console.error('加载作业失败:', assignmentError)
        const errorMsg = assignmentError.response?.data?.detail || assignmentError.message || '未知错误'
        
        // 如果是404，说明作业不存在
        if (assignmentError.response?.status === 404) {
          message.warning('作业不存在或已被删除')
        } else {
          message.error('加载作业失败：' + errorMsg)
        }
        setAssignment(null)
        setLoading(false)
        return
      }
      
      try {
        const submissionRes = await api.get(`/submissions`, { params: { assignment_id: id } })
        submissionData = submissionRes.data && submissionRes.data.length > 0 ? submissionRes.data[0] : null
      } catch (submissionError) {
        console.error('加载提交信息失败:', submissionError)
        // 提交信息加载失败不影响页面显示
        submissionData = null
      }
      
      // 更新状态
      if (assignmentData) {
        setAssignment(assignmentData)
      }
      setSubmission(submissionData)
      
      // 如果有提交，加载预览（但不阻塞页面显示）
      if (submissionData && submissionData.versions && submissionData.versions.length > 0) {
        const latestVersion = submissionData.versions[submissionData.versions.length - 1]
        // 异步加载预览，不阻塞主流程
        api.get(`/document/submissions/${latestVersion.id}/preview`)
          .then(res => {
            setPreviewHtml(res.data)
          })
          .catch(error => {
            console.error('Failed to load preview:', error)
            // 预览加载失败不影响页面显示
          })
      } else {
        setPreviewHtml('')
      }
    } catch (error) {
      console.error('加载数据失败:', error)
      // 如果加载失败，至少保留已有的 assignment 数据
      if (!assignment) {
        const errorMsg = error.response?.data?.detail || error.message || '未知错误'
        message.error('加载失败：' + errorMsg)
        // 不立即导航，让用户看到错误信息
      } else {
        // 有现有数据，只显示警告，不导航离开
        console.warn('部分数据加载失败，保留现有页面')
      }
    } finally {
      setLoading(false)
    }
  }

  const handleUpload = async (file) => {
    // 不进行前端验证，让后端处理所有验证
    // 只做基本检查，避免明显错误
    if (!file) {
      message.error('请选择文件')
      return false
    }
    
    console.log('开始上传文件:', { filename: file.name, size: file.size, type: file.type })

    const formData = new FormData()
    formData.append('file', file)

    try {
      setLoading(true)
      message.loading({ content: '正在上传文件...', key: 'upload', duration: 0 })
      
      const response = await api.post(`/submissions/assignments/${id}/submit`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 600000 // 10分钟超时，用于大文件上传
      })
      
      message.success({ content: '提交成功', key: 'upload' })
      
      // 重新加载数据
      try {
        await loadData()
      } catch (reloadError) {
        console.error('重新加载数据失败:', reloadError)
        // 即使重新加载失败，也尝试只刷新提交信息
        try {
          const submissionRes = await api.get(`/submissions`, { params: { assignment_id: id } }).catch(() => ({ data: [] }))
          const submissionData = submissionRes.data && submissionRes.data.length > 0 ? submissionRes.data[0] : null
          setSubmission(submissionData)
        } catch (submissionError) {
          console.error('刷新提交信息失败:', submissionError)
        }
        setLoading(false)
      }
    } catch (error) {
      console.error('上传失败:', error)
      // 从后端获取详细的错误信息（后端会返回中文错误消息）
      const errorMsg = error.response?.data?.detail || error.response?.data?.message || error.message || '未知错误'
      message.error({ 
        content: `提交失败：${errorMsg}`, 
        key: 'upload',
        duration: 5 // 显示5秒，让用户有时间看到错误信息
      })
      setLoading(false)
    }
    
    return false // 阻止默认上传行为
  }

  // 如果正在加载且没有 assignment 数据，显示加载中
  if (loading && !assignment) {
    return (
      <div style={{ padding: '24px', textAlign: 'center' }}>
        <div>加载中...</div>
      </div>
    )
  }

  // 如果 assignment 不存在，显示错误信息
  if (!assignment) {
    return (
      <div style={{ padding: '24px' }}>
        <Button
          icon={<ArrowLeftOutlined />}
          onClick={() => navigate('/student/assignments')}
          style={{ marginBottom: 16 }}
        >
          返回
        </Button>
        <Card>
          <div style={{ textAlign: 'center', padding: '40px 0' }}>
            <div style={{ fontSize: '16px', color: '#999', marginBottom: 16 }}>
              作业不存在或加载失败
            </div>
            <Button type="primary" onClick={() => navigate('/student/assignments')}>
              返回作业列表
            </Button>
          </div>
        </Card>
      </div>
    )
  }

  const deadline = assignment ? dayjs(assignment.deadline) : null
  const isOverdue = deadline && deadline.isBefore(dayjs())
  const timeRemaining = deadline ? deadline.valueOf() - dayjs().valueOf() : 0

  return (
    <div>
      <Button
        icon={<ArrowLeftOutlined />}
        onClick={() => navigate('/student/assignments')}
        style={{ marginBottom: 16 }}
      >
        返回
      </Button>

      <Row gutter={16}>
        <Col span={16}>
          <Card title={assignment.title} style={{ marginBottom: 16 }}>
            <Descriptions column={2}>
              <Descriptions.Item label="课程">{assignment.course_name}</Descriptions.Item>
              <Descriptions.Item label="截止时间">
                {deadline ? deadline.format('YYYY-MM-DD HH:mm') : '-'}
                {deadline && !isOverdue && (
                  <div style={{ marginTop: 8 }}>
                    <Countdown
                      value={deadline.valueOf()}
                      format="D 天 H 时 m 分 s 秒"
                      onFinish={() => message.warning('作业已截止')}
                    />
                  </div>
                )}
                {isOverdue && (
                  <Tag color="red" style={{ marginLeft: 8 }}>已过期</Tag>
                )}
              </Descriptions.Item>
              <Descriptions.Item label="状态">
                {submission ? (
                  (() => {
                    const status = submission.status?.value || submission.status
                    const statusMap = {
                      submitted: { color: 'blue', text: '已提交' },
                      graded: { color: 'green', text: '已批改' },
                      need_revision: { color: 'orange', text: '需修改' },
                      completed: { color: 'green', text: '已完成' },
                      pending: { color: 'default', text: '待提交' },
                    }
                    const info = statusMap[status] || { color: 'default', text: status }
                    return <Tag color={info.color}>{info.text}</Tag>
                  })()
                ) : (
                  <Tag color="orange">未提交</Tag>
                )}
              </Descriptions.Item>
              {submission && (
                <Descriptions.Item label="当前版本">v{submission.current_version}</Descriptions.Item>
              )}
            </Descriptions>

            {assignment.description && (
              <div style={{ marginTop: 16 }}>
                <strong>作业要求：</strong>
                <div style={{ marginTop: 8, padding: 12, background: '#f5f5f5', borderRadius: 4 }}>
                  <div dangerouslySetInnerHTML={{ __html: assignment.description }} />
                </div>
              </div>
            )}

            {assignment.template_file_path && (
              <div style={{ marginTop: 16 }}>
                <Button
                  icon={<DownloadOutlined />}
                  onClick={async () => {
                    try {
                      const response = await api.get(`/assignments/${assignment.id}/template`, {
                        responseType: 'blob'
                      })
                      const url = window.URL.createObjectURL(new Blob([response.data]))
                      const link = document.createElement('a')
                      link.href = url
                      link.setAttribute('download', `template_${assignment.id}.docx`)
                      document.body.appendChild(link)
                      link.click()
                      link.remove()
                      message.success('模板下载成功')
                    } catch (error) {
                      message.error('模板下载失败')
                    }
                  }}
                  type="primary"
                  block
                >
                  下载作业模板
                </Button>
              </div>
            )}
          </Card>
        </Col>
        <Col span={8}>
          <Card title="作业要求" style={{ marginBottom: 16 }}>
            {assignment.description && (
              <div style={{ marginBottom: 16 }}>
                <strong>作业描述：</strong>
                <div style={{ marginTop: 8, fontSize: '12px', color: '#666' }}>
                  {assignment.description.replace(/<[^>]*>/g, '').substring(0, 200)}...
                </div>
              </div>
            )}

            {assignment.template_file_path && (
              <div>
                <Button
                  icon={<DownloadOutlined />}
                  onClick={async () => {
                    try {
                      const response = await api.get(`/assignments/${assignment.id}/template`, {
                        responseType: 'blob'
                      })
                      const url = window.URL.createObjectURL(new Blob([response.data]))
                      const link = document.createElement('a')
                      link.href = url
                      link.setAttribute('download', `template_${assignment.id}.docx`)
                      document.body.appendChild(link)
                      link.click()
                      link.remove()
                      message.success('模板下载成功')
                    } catch (error) {
                      message.error('模板下载失败')
                    }
                  }}
                  block
                >
                  下载作业模板
                </Button>
              </div>
            )}
          </Card>
        </Col>
      </Row>

      {submission && submission.versions && submission.versions.length > 0 && (
        <Card title="提交历史" style={{ marginBottom: 16 }}>
          <Tabs 
            defaultActiveKey="versions"
            items={[
              {
                key: 'versions',
                label: '版本列表',
                children: (
                  <Timeline>
                    {submission.versions.map((version, index) => (
                      <Timeline.Item key={version.id}>
                        <div>
                          <strong>版本 {version.version}</strong>
                          <span style={{ marginLeft: 16, color: '#999' }}>
                            {dayjs(version.submitted_at).format('YYYY-MM-DD HH:mm:ss')}
                          </span>
                          <Space style={{ marginLeft: 16 }}>
                            <Button
                              type="link"
                              icon={<DownloadOutlined />}
                              onClick={() => {
                                window.open(`/api/files/submissions/${version.id}/download`)
                              }}
                            >
                              下载
                            </Button>
                            <Button
                              type="link"
                              icon={<EyeOutlined />}
                              onClick={async () => {
                                try {
                                  const previewRes = await fetch(`/api/document/submissions/${version.id}/preview`, {
                                    headers: {
                                      'Authorization': `Bearer ${localStorage.getItem('token')}`
                                    }
                                  })
                                  const html = await previewRes.text()
                                  setPreviewHtml(html)
                                } catch (error) {
                                  message.error('加载预览失败')
                                }
                              }}
                            >
                              预览
                            </Button>
                          </Space>
                        </div>
                      </Timeline.Item>
                    ))}
                  </Timeline>
                )
              },
              {
                key: 'preview',
                label: '文档预览',
                children: previewHtml ? (
                  <iframe
                    srcDoc={previewHtml}
                    style={{ width: '100%', height: '600px', border: 'none' }}
                    title="文档预览"
                  />
                ) : (
                  <div>请先选择一个版本进行预览</div>
                )
              }
            ]}
          />
        </Card>
      )}

      <Card title="提交作业">
        <input
          type="file"
          ref={fileInputRef}
          style={{ display: 'none' }}
          onChange={(e) => {
            const file = e.target.files?.[0]
            if (file) {
              handleUpload(file)
            }
            // 重置input，允许重复选择同一文件
            e.target.value = ''
          }}
        />
        <Button 
          icon={<UploadOutlined />} 
          type="primary" 
          size="large"
          onClick={() => {
            fileInputRef.current?.click()
          }}
        >
          选择文件并提交
        </Button>
        <div style={{ marginTop: 16, color: '#999' }}>
          支持上传报告文件
        </div>
      </Card>

      {submission?.grading_result && (
        <Card style={{ marginTop: 16 }}>
          <Button
            type="primary"
            onClick={() => navigate(`/student/assignments/${id}/result`)}
          >
            查看批改结果
          </Button>
        </Card>
      )}
    </div>
  )
}

export default SubmissionDetail

