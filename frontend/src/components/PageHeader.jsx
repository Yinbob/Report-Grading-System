import React from 'react'
import { Space } from 'antd'

export default function PageHeader({ title, subtitle, extra }) {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        marginBottom: 20,
        paddingBottom: subtitle ? 16 : 0,
        borderBottom: subtitle ? '1px solid var(--color-border-light)' : 'none',
      }}
    >
      <div>
        <h1 style={{ margin: 0, fontSize: 20, fontWeight: 600, color: 'var(--color-text-primary)' }}>
          {title}
        </h1>
        {subtitle && (
          <p style={{ margin: '4px 0 0', fontSize: 13, color: 'var(--color-text-tertiary)' }}>
            {subtitle}
          </p>
        )}
      </div>
      {extra && <Space size={12}>{extra}</Space>}
    </div>
  )
}
