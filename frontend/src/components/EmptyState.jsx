import React from 'react'
import { Button, Empty } from 'antd'
import { PlusOutlined } from '@ant-design/icons'

export default function EmptyState({ icon, title, description, actionText, onAction }) {
  return (
    <div
      className="fade-in"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '64px 24px',
      }}
    >
      <Empty
        image={icon || Empty.PRESENTED_IMAGE_SIMPLE}
        description={
          <div>
            <div style={{ fontSize: 16, fontWeight: 500, color: 'var(--color-text-primary)', marginBottom: 8 }}>
              {title || '暂无数据'}
            </div>
            {description && (
              <div style={{ color: 'var(--color-text-tertiary)', marginBottom: 16 }}>
                {description}
              </div>
            )}
            {actionText && onAction && (
              <Button type="primary" icon={<PlusOutlined />} onClick={onAction}>
                {actionText}
              </Button>
            )}
          </div>
        }
      />
    </div>
  )
}
