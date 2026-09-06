import React from 'react'
import { Skeleton, Card, Row, Col } from 'antd'

export function TableSkeleton({ rows = 5 }) {
  return (
    <Card style={{ marginTop: 16 }}>
      <Skeleton active paragraph={{ rows }} />
    </Card>
  )
}

export function PageSkeleton() {
  return (
    <div style={{ padding: '0 0 24px' }}>
      <Skeleton active paragraph={{ rows: 0 }} style={{ marginBottom: 16 }} />
      <Card>
        <Skeleton active paragraph={{ rows: 8 }} />
      </Card>
    </div>
  )
}

export function WorkspaceSkeleton() {
  return (
    <Row gutter={[16, 16]}>
      <Col xs={24} xl={15}>
        <Card style={{ minHeight: 400 }}>
          <Skeleton active paragraph={{ rows: 12 }} />
        </Card>
      </Col>
      <Col xs={24} xl={9}>
        <Card style={{ marginBottom: 16 }}>
          <Skeleton active paragraph={{ rows: 3 }} title={false} />
        </Card>
        <Card style={{ marginBottom: 16 }}>
          <Skeleton active paragraph={{ rows: 4 }} />
        </Card>
        <Card>
          <Skeleton active paragraph={{ rows: 6 }} />
        </Card>
      </Col>
    </Row>
  )
}

export function AnalyticsSkeleton() {
  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <Skeleton.Button active block style={{ width: '100%', height: 40 }} />
      </div>
      <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
        {[1, 2, 3, 4].map((i) => (
          <Col xs={12} sm={6} key={i}>
            <Card>
              <Skeleton active paragraph={{ rows: 1 }} title={{ width: '60%' }} />
            </Card>
          </Col>
        ))}
      </Row>
      <Card style={{ marginBottom: 16 }}>
        <Skeleton active paragraph={{ rows: 4 }} />
      </Card>
      <Card>
        <Skeleton active paragraph={{ rows: 6 }} />
      </Card>
    </div>
  )
}
