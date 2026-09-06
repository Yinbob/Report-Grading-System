import React, { useState, useEffect, useMemo } from 'react'
import { Card, Row, Col, Button, Table, message, Space } from 'antd'
import { DownloadOutlined } from '@ant-design/icons'
import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer } from 'recharts'
import api, { getErrorMessage } from '../../services/api'
import { downloadBlob } from '../../utils/blobDownload'
import { formatApiDateTimeChina } from '../../utils/formatApiDateTime'
import PageHeader from '../../components/PageHeader'
import EmptyState from '../../components/EmptyState'
import { AnalyticsSkeleton } from '../../components/PageSkeleton'

const Analytics = () => {
  const [summary, setSummary] = useState(null)
  const [distribution, setDistribution] = useState(null)
  const [loading, setLoading] = useState(false)
  const [gradeTable, setGradeTable] = useState([])

  useEffect(() => {
    loadAnalytics()
  }, [])

  const loadAnalytics = async () => {
    setLoading(true)
    try {
      // 获取所有批改结果
      const resultsRes = await api.get('/grading/all-grading-results')
      const allResults = Array.isArray(resultsRes.data) ? resultsRes.data : []
      
      // 只保留已批改的文档（使用后端返回的 is_graded 标识）
      const results = allResults.filter(r => r.is_graded === true)
      
      // 计算统计数据
      const totalCount = results.length
      const avgScore = results.length > 0 
        ? results.reduce((sum, r) => sum + (r.total_score || 0), 0) / results.length 
        : 0
      
      setSummary({
        total_students: totalCount,
        submitted_count: totalCount,
        not_submitted_count: 0,
        graded_count: totalCount,
        average_score: Math.round(avgScore * 100) / 100
      })
      
      // 计算成绩分布
      const dist = {
        '0-59': 0,
        '60-69': 0,
        '70-79': 0,
        '80-89': 0,
        '90-100': 0
      }
      results.forEach(r => {
        const score = r.total_score || 0
        if (score < 60) dist['0-59']++
        else if (score < 70) dist['60-69']++
        else if (score < 80) dist['70-79']++
        else if (score < 90) dist['80-89']++
        else dist['90-100']++
      })
      setDistribution(dist)
      
      // 设置成绩表格数据
      setGradeTable(results.map(r => ({
        '文件名': r.filename,
        '学生姓名': r.student_name,
        '学号': r.student_id,
        '课程': r.course_name,
        '总分': r.total_score || 0,
        '批改时间': formatApiDateTimeChina(r.created_at),
      })))
    } catch (error) {
      console.error('加载失败:', error)
      message.error('加载失败：' + getErrorMessage(error))
    } finally {
      setLoading(false)
    }
  }

  const handleExport = async () => {
    try {
      // 导出扣分表和得分表
      const [deductionRes, scoreRes] = await Promise.all([
        api.post('/analytics/export/deduction-table', null, {
          responseType: 'blob'
        }),
        api.post('/analytics/export/score-table', null, {
          responseType: 'blob'
        })
      ])
      
      // 下载扣分表
      const deductionUrl = window.URL.createObjectURL(new Blob([deductionRes.data]))
      const deductionLink = window.document.createElement('a')
      deductionLink.href = deductionUrl
      deductionLink.setAttribute('download', `扣分表_${dayjs().format('YYYYMMDD')}.csv`)
      window.document.body.appendChild(deductionLink)
      deductionLink.click()
      deductionLink.remove()
      window.URL.revokeObjectURL(deductionUrl)
      
      // 延迟下载得分表，避免浏览器阻止多个下载
      setTimeout(() => {
        const scoreUrl = window.URL.createObjectURL(new Blob([scoreRes.data]))
        const scoreLink = window.document.createElement('a')
        scoreLink.href = scoreUrl
        scoreLink.setAttribute('download', `得分表_${dayjs().format('YYYYMMDD')}.csv`)
        window.document.body.appendChild(scoreLink)
        scoreLink.click()
        scoreLink.remove()
        window.URL.revokeObjectURL(scoreUrl)
      }, 500)
      
      message.success('导出成功')
    } catch (error) {
      console.error('导出失败:', error)
      message.error('导出失败：' + getErrorMessage(error))
    }
  }

  const handleExportReports = async () => {
    try {
      message.loading('正在导出报告，请稍候...', 0)

      const response = await api.post('/analytics/export/all-reports', null, {
        responseType: 'blob',
        timeout: 120000  // 增加超时时间到2分钟
      })

      message.destroy() // 关闭loading消息

      const url = window.URL.createObjectURL(new Blob([response.data]))
      const link = window.document.createElement('a')
      link.href = url
      link.setAttribute('download', `所有评分报告_${dayjs().format('YYYYMMDD')}.zip`)
      window.document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
      message.success('导出成功')
    } catch (error) {
      message.destroy() // 关闭loading消息
      console.error('导出失败:', error)

      if (error.code === 'ECONNABORTED') {
        message.error('导出超时：数据量较大，请稍后重试或联系管理员')
      } else {
        message.error('导出失败：' + getErrorMessage(error))
      }
    }
  }

  const distributionData = distribution ? Object.entries(distribution).map(([range, count]) => ({ range, count })) : []

  const gradeTableColumns = gradeTable.length > 0 ? Object.keys(gradeTable[0]).map(key => ({
    title: key,
    dataIndex: key,
    key: key,
    sorter: (a, b) => {
      const aVal = a[key], bVal = b[key]
      if (!isNaN(aVal) && !isNaN(bVal)) return Number(aVal) - Number(bVal)
      return String(aVal).localeCompare(String(bVal))
    }
  })) : []

  if (loading) return <AnalyticsSkeleton />

  if (!summary && !loading) {
    return (
      <div>
        <PageHeader title="数据统计" />
        <EmptyState
          title="暂无数据"
          description="请先完成文档批改后再查看统计数据"
        />
      </div>
    )
  }

  return (
    <div>
      <PageHeader
        title="数据统计"
        extra={
          <Space>
            <Button icon={<DownloadOutlined />} onClick={handleExport} type="primary">导出成绩</Button>
            <Button icon={<DownloadOutlined />} onClick={handleExportReports}>导出所有报告</Button>
          </Space>
        }
      />

      {summary && (
        <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
          <Col xs={12} sm={6}>
            <Card>
              <div style={{ fontSize: 13, color: 'var(--color-text-secondary)' }}>总人数</div>
              <div style={{ fontSize: 24, fontWeight: 'bold', color: 'var(--color-text-primary)' }}>{summary.total_students}</div>
            </Card>
          </Col>
          <Col xs={12} sm={6}>
            <Card>
              <div style={{ fontSize: 13, color: 'var(--color-text-secondary)' }}>已提交</div>
              <div style={{ fontSize: 24, fontWeight: 'bold', color: 'var(--color-success)' }}>{summary.submitted_count}</div>
            </Card>
          </Col>
          <Col xs={12} sm={6}>
            <Card>
              <div style={{ fontSize: 13, color: 'var(--color-text-secondary)' }}>未提交</div>
              <div style={{ fontSize: 24, fontWeight: 'bold', color: 'var(--color-error)' }}>{summary.not_submitted_count}</div>
            </Card>
          </Col>
          <Col xs={12} sm={6}>
            <Card>
              <div style={{ fontSize: 13, color: 'var(--color-text-secondary)' }}>平均分</div>
              <div style={{ fontSize: 24, fontWeight: 'bold', color: 'var(--color-primary)' }}>{summary.average_score}</div>
            </Card>
          </Col>
        </Row>
      )}

      {distribution && (
        <Card title="成绩分布" style={{ marginBottom: 16 }}>
          <ResponsiveContainer width="100%" height={300}>
            <BarChart data={distributionData}>
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis dataKey="range" />
              <YAxis />
              <Tooltip />
              <Legend />
              <Bar dataKey="count" fill="var(--color-primary)" />
            </BarChart>
          </ResponsiveContainer>
        </Card>
      )}

      <Card title="详细成绩">
        <Table
          columns={gradeTableColumns}
          dataSource={gradeTable.map((row, index) => ({ ...row, key: index }))}
          pagination={{ pageSize: 20 }}
          scroll={{ x: 'max-content' }}
          loading={loading}
        />
      </Card>
    </div>
  )
}

export default Analytics

