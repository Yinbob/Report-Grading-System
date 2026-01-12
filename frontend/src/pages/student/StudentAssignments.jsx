import React, { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { Card, List, Tag, Button, Input, Select, Empty, Space, message } from 'antd'
import { FileTextOutlined, ClockCircleOutlined, DownloadOutlined } from '@ant-design/icons'
import api from '../../services/api'
import dayjs from 'dayjs'

const StudentAssignments = () => {
  const [assignments, setAssignments] = useState([])
  const [loading, setLoading] = useState(true)
  const [statusFilter, setStatusFilter] = useState('all')
  const [searchText, setSearchText] = useState('')
  const navigate = useNavigate()

  useEffect(() => {
    loadAssignments()
  }, [])

  const loadAssignments = async () => {
    try {
      const response = await api.get('/assignments/my-assignments')
      setAssignments(Array.isArray(response.data) ? response.data : [])
    } catch (error) {
      console.error('Failed to load assignments:', error)
      setAssignments([])
    } finally {
      setLoading(false)
    }
  }

  const getStatusTag = (assignment) => {
    const now = dayjs()
    const deadline = dayjs(assignment.deadline)
    
    if (!assignment.submission) {
      if (now.isAfter(deadline)) {
        return <Tag color="red">已过期</Tag>
      }
      return <Tag color="orange">待提交</Tag>
    }
    
    const status = assignment.submission?.status || assignment.submission?.status?.value || 'pending'
    const statusMap = {
      submitted: { color: 'blue', text: '已提交' },
      graded: { color: 'green', text: '已批改' },
      need_revision: { color: 'orange', text: '需修改' },
      completed: { color: 'green', text: '已完成' },
      pending: { color: 'default', text: '待提交' },
    }
    
    const statusInfo = statusMap[status] || { color: 'default', text: status }
    return <Tag color={statusInfo.color}>{statusInfo.text}</Tag>
  }

  const filteredAssignments = assignments.filter(assignment => {
    // 状态筛选
    if (statusFilter !== 'all') {
      if (statusFilter === 'pending' && assignment.submission) {
        return false
      }
      if (statusFilter === 'submitted' && (!assignment.submission || assignment.submission.status !== 'submitted')) {
        return false
      }
      if (statusFilter === 'graded' && (!assignment.submission || assignment.submission.status !== 'graded')) {
        return false
      }
    }
    
    // 搜索筛选
    if (searchText) {
      const searchLower = searchText.toLowerCase()
      return (
        assignment.title.toLowerCase().includes(searchLower) ||
        assignment.course_name.toLowerCase().includes(searchLower)
      )
    }
    
    return true
  })

  return (
    <div>
      <div style={{ marginBottom: 16, display: 'flex', gap: 16 }}>
        <Select
          value={statusFilter}
          onChange={setStatusFilter}
          style={{ width: 200 }}
        >
          <Select.Option value="all">全部</Select.Option>
          <Select.Option value="pending">待提交</Select.Option>
          <Select.Option value="submitted">已提交</Select.Option>
          <Select.Option value="graded">已批改</Select.Option>
        </Select>
        <Input.Search 
          placeholder="搜索作业" 
          style={{ width: 300 }}
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
          onSearch={(value) => setSearchText(value)}
          allowClear
        />
      </div>

      {loading ? (
        <div>加载中...</div>
      ) : filteredAssignments.length === 0 ? (
        <Empty description="暂无作业" />
      ) : (
        <List
          grid={{ gutter: 16, xs: 1, sm: 2, md: 2, lg: 3, xl: 3 }}
          dataSource={filteredAssignments}
          renderItem={(assignment) => (
            <List.Item>
              <Card
                title={assignment.title}
                extra={getStatusTag(assignment)}
                actions={[
                  <Button
                    key="detail"
                    type="primary"
                    onClick={() => navigate(`/student/assignments/${assignment.id}`)}
                  >
                    查看详情
                  </Button>
                ]}
              >
                <div style={{ marginBottom: 8 }}>
                  <strong>课程：</strong>{assignment.course_name}
                </div>
                <div style={{ marginBottom: 8 }}>
                  <ClockCircleOutlined /> 截止时间：{dayjs(assignment.deadline).format('YYYY-MM-DD HH:mm')}
                </div>
                {assignment.template_file_path && (
                  <div style={{ marginBottom: 8 }}>
                    <Button
                      icon={<DownloadOutlined />}
                      size="small"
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
                    >
                      下载模板
                    </Button>
                  </div>
                )}
                {assignment.submission?.grading_result?.total_score && (
                  <div>
                    <strong>分数：</strong>
                    <span style={{ fontSize: '18px', color: '#1890ff', fontWeight: 'bold' }}>
                      {assignment.submission.grading_result.total_score}
                    </span>
                  </div>
                )}
              </Card>
            </List.Item>
          )}
        />
      )}
    </div>
  )
}

export default StudentAssignments

