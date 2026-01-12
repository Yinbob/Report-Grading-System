import React, { useState, useEffect } from 'react'
import { Card, Descriptions, Button, Form, Input, message, Space } from 'antd'
import { UserOutlined } from '@ant-design/icons'
import { useAuth } from '../contexts/AuthContext'
import api from '../services/api'

const Profile = () => {
  const { user, login } = useAuth()
  const [loading, setLoading] = useState(false)
  const [form] = Form.useForm()

  useEffect(() => {
    if (user) {
      form.setFieldsValue({
        name: user.name,
        email: user.email,
        username: user.username,
        student_id: user.student_id || '',
      })
    }
  }, [user, form])

  const handleUpdate = async (values) => {
    setLoading(true)
    try {
      await api.put('/users/profile', values)
      message.success('更新成功')
      // 重新加载用户信息
      const response = await api.get('/users/profile')
      // 更新 context 中的用户信息
      window.location.reload() // 简单方式刷新
    } catch (error) {
      message.error('更新失败：' + (error.response?.data?.detail || '未知错误'))
    } finally {
      setLoading(false)
    }
  }

  if (!user) {
    return <div>加载中...</div>
  }

  return (
    <div>
      <Card title="个人信息" style={{ maxWidth: 800, margin: '0 auto' }}>
        <Form
          form={form}
          layout="vertical"
          onFinish={handleUpdate}
          initialValues={{
            name: user.name,
            email: user.email,
            username: user.username,
            student_id: user.student_id || '',
          }}
        >
          <Form.Item
            name="name"
            label="姓名"
            rules={[{ required: true, message: '请输入姓名' }]}
          >
            <Input />
          </Form.Item>

          <Form.Item
            name="email"
            label="邮箱"
            rules={[
              { required: true, message: '请输入邮箱' },
              { type: 'email', message: '请输入有效的邮箱地址' }
            ]}
          >
            <Input />
          </Form.Item>

          <Form.Item
            name="username"
            label="用户名"
            rules={[{ required: true, message: '请输入用户名' }]}
          >
            <Input disabled />
          </Form.Item>

          {user.role === 'student' && (
            <Form.Item
              name="student_id"
              label="学号"
            >
              <Input disabled />
            </Form.Item>
          )}

          <Form.Item>
            <Space>
              <Button type="primary" htmlType="submit" loading={loading}>
                更新信息
              </Button>
            </Space>
          </Form.Item>
        </Form>

        <div style={{ marginTop: 24, paddingTop: 24, borderTop: '1px solid #f0f0f0' }}>
          <Descriptions title="账户信息" column={1} bordered>
            <Descriptions.Item label="角色">
              {user.role === 'student' ? '学生' : user.role === 'teacher' ? '教师' : '管理员'}
            </Descriptions.Item>
            <Descriptions.Item label="账户状态">
              {user.is_active ? '正常' : '已禁用'}
            </Descriptions.Item>
          </Descriptions>
        </div>
      </Card>
    </div>
  )
}

export default Profile

