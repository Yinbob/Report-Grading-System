import React from 'react'
import { Card, Descriptions } from 'antd'
import { UserOutlined } from '@ant-design/icons'

/**
 * 个人信息页（本地使用无需登录，仅展示当前使用说明）
 */
const Profile = () => {
  return (
    <div>
      <Card title="个人信息" style={{ maxWidth: 800, margin: '0 auto' }}>
        <Descriptions column={1} bordered>
          <Descriptions.Item label="当前用户">
            <UserOutlined /> 教师（本地使用）
          </Descriptions.Item>
          <Descriptions.Item label="说明">
            本系统为本地批改使用，无需登录即可使用批改中心、规则配置、快速查重等功能。
          </Descriptions.Item>
        </Descriptions>
      </Card>
    </div>
  )
}

export default Profile
