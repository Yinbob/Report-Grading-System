import React from 'react'
import { Card, Progress, Typography } from 'antd'
import { LoadingOutlined, CheckCircleOutlined, CloseCircleOutlined } from '@ant-design/icons'

const { Text } = Typography

export default function PollingProgressCard({ title, percent, current, total, failedCount, status, extra }) {
  const isCompleted = status === 'completed'
  const isFailed = status === 'failed'
  const isActive = !isCompleted && !isFailed && (percent > 0)

  const statusIcon = isCompleted ? (
    <CheckCircleOutlined style={{ color: 'var(--color-success)', fontSize: 18 }} />
  ) : isFailed ? (
    <CloseCircleOutlined style={{ color: 'var(--color-error)', fontSize: 18 }} />
  ) : (
    <LoadingOutlined style={{ color: 'var(--color-primary)', fontSize: 18 }} />
  )

  return (
    <Card
      size="small"
      style={{ marginBottom: 16 }}
      styles={{ body: { padding: '16px 20px' } }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        {statusIcon}
        <div style={{ flex: 1 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <Text strong>{title}</Text>
            {isCompleted && (
              <Text style={{ color: 'var(--color-success)', fontSize: 13 }}>已完成</Text>
            )}
          </div>
          <Progress
            percent={Math.round(percent)}
            size="small"
            status={isFailed ? 'exception' : isCompleted ? 'success' : 'active'}
            strokeColor={
              isActive
                ? { '0%': 'var(--color-primary)', '100%': 'var(--color-success)' }
                : undefined
            }
          />
          <div style={{ marginTop: 6, display: 'flex', gap: 12 }}>
            <Text style={{ fontSize: 12, color: 'var(--color-text-tertiary)' }}>
              {current !== undefined && total ? `${current} / ${total}` : ''}
            </Text>
            {failedCount > 0 && (
              <Text style={{ fontSize: 12, color: 'var(--color-error)' }}>
                失败 {failedCount} 个
              </Text>
            )}
          </div>
        </div>
        {extra && <div>{extra}</div>}
      </div>
    </Card>
  )
}
