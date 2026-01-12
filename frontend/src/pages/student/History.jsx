import React, { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { Table, Tag, Button } from 'antd'
import api from '../../services/api'
import dayjs from 'dayjs'

const History = () => {
  const [data, setData] = useState([])
  const [loading, setLoading] = useState(true)
  const navigate = useNavigate()

  useEffect(() => {
    loadHistory()
  }, [])

  const loadHistory = async () => {
    try {
      const response = await api.get('/submissions')
      const submissions = response.data || []
      // 格式化数据，添加作业信息
      const formattedData = submissions.map(submission => {
        const latestVersion = submission.versions && submission.versions.length > 0 
          ? submission.versions[submission.versions.length - 1] 
          : null
        return {
          id: submission.id,
          assignment_id: submission.assignment_id,
          assignment_title: submission.assignment?.title || '未知作业',
          course_name: submission.assignment?.course_name || '未知课程',
          submitted_at: latestVersion?.submitted_at,
          status: submission.status?.value || submission.status,
          total_score: submission.grading_result?.total_score,
        }
      })
      setData(formattedData)
    } catch (error) {
      console.error('Failed to load history:', error)
    } finally {
      setLoading(false)
    }
  }

  const columns = [
    {
      title: '作业名称',
      dataIndex: 'assignment_title',
      key: 'assignment_title',
    },
    {
      title: '课程',
      dataIndex: 'course_name',
      key: 'course_name',
    },
    {
      title: '提交时间',
      dataIndex: 'submitted_at',
      key: 'submitted_at',
      render: (text) => text ? dayjs(text).format('YYYY-MM-DD HH:mm') : '-',
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      render: (status) => {
        const statusMap = {
          submitted: { color: 'blue', text: '已提交' },
          graded: { color: 'green', text: '已批改' },
          need_revision: { color: 'orange', text: '需修改' },
        }
        const info = statusMap[status] || { color: 'default', text: status }
        return <Tag color={info.color}>{info.text}</Tag>
      },
    },
    {
      title: '分数',
      dataIndex: 'total_score',
      key: 'total_score',
      render: (score) => score ? <strong>{score}</strong> : '-',
    },
    {
      title: '操作',
      key: 'action',
      render: (_, record) => (
        <Button
          type="link"
          onClick={() => navigate(`/student/assignments/${record.assignment_id}/result?submission_id=${record.id}`)}
        >
          查看详情
        </Button>
      ),
    },
  ]

  return (
    <div>
      <Table
        columns={columns}
        dataSource={data}
        loading={loading}
        rowKey="id"
      />
    </div>
  )
}

export default History

