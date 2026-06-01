import React, { useEffect, useState } from 'react'
import { Card, Form, Input, InputNumber, Button, message, Space, Alert, Typography } from 'antd'
import { SaveOutlined, ApiOutlined, DatabaseOutlined } from '@ant-design/icons'
import api, { getErrorMessage } from '../../services/api'

const DatabaseConfig = () => {
  const [form] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [testing, setTesting] = useState(false)
  const [status, setStatus] = useState(null)

  const load = async () => {
    try {
      const { data } = await api.get('/database-connection')
      setStatus(data)
      form.setFieldsValue({
        connection_name:
          data.connection_name ||
          (data.engine === 'sqlite' ? '本地 SQLite' : ''),
        host: data.host || 'localhost',
        port: data.port ?? 3306,
        username: data.username || 'root',
        password: '',
        database: data.database || '',
      })
    } catch (e) {
      message.error('加载数据库配置失败：' + getErrorMessage(e))
    }
  }

  useEffect(() => {
    load()
  }, [])

  const onTest = async () => {
    try {
      const v = await form.validateFields()
      setTesting(true)
      const { data } = await api.post('/database-connection/test', {
        connection_name: v.connection_name,
        host: v.host,
        port: v.port,
        username: v.username,
        password: v.password,
        database: v.database,
      })
      if (data.ok) {
        message.success(data.message)
      } else {
        message.error(data.message)
      }
    } catch (e) {
      if (e?.errorFields) return
      message.error(getErrorMessage(e))
    } finally {
      setTesting(false)
    }
  }

  const onSave = async () => {
    try {
      const v = await form.validateFields()
      setLoading(true)
      const { data } = await api.post(
        '/database-connection',
        {
          connection_name: v.connection_name,
          host: v.host,
          port: v.port,
          username: v.username,
          password: v.password,
          database: v.database,
          restart_after_save: true,
        },
        { timeout: 60000 }
      )
      message.success(data.message || '已保存')
      if (data.will_restart) {
        setTimeout(() => {
          window.location.reload()
        }, 2000)
      } else {
        await load()
      }
    } catch (e) {
      if (e?.response?.data?.detail) {
        message.error(typeof e.response.data.detail === 'string' ? e.response.data.detail : JSON.stringify(e.response.data.detail))
      } else if (e?.errorFields) {
        return
      } else if (e?.code === 'ECONNABORTED' || e?.message?.includes('timeout')) {
        message.error('请求超时。若已保存成功，后端可能正在重启，请稍后刷新页面或重新打开「数据库配置」。')
      } else if (!e?.response && e?.message) {
        message.error('网络中断（后端可能已重启）：' + e.message + ' 请刷新页面后再试。')
      } else {
        message.error(getErrorMessage(e))
      }
    } finally {
      setLoading(false)
    }
  }

  return (
    <div>
      <Typography.Title level={4}>
        <DatabaseOutlined /> 数据库连接（默认 SQLite）
      </Typography.Title>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="默认使用 SQLite"
        description="未配置 MySQL 时，后端使用 backend 目录下的 course_grading.db。需要 MySQL 时在下方填写连接信息并保存；也可自行编辑 backend/.env 中的 DATABASE_URL 后重启。"
      />
      <Alert
        type="warning"
        showIcon
        style={{ marginBottom: 16 }}
        message="安全提示"
        description="密码会写入本机 backend/.env，仅适合教师单机或可信内网。点击「保存并重启」会先写入 .env，再自动重启后端进程以加载新库；若从 IDE 调试启动或重启失败，请手动停掉再运行 run.py。"
      />
      {status?.database_url_masked && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="当前运行中的连接（摘要）"
          description={status.database_url_masked}
        />
      )}
      <Card title="连接参数">
        <Form
          form={form}
          layout="vertical"
          initialValues={{
            connection_name: '本地 SQLite',
            host: 'localhost',
            port: 3306,
            username: 'root',
            database: '',
          }}
        >
          <Form.Item name="connection_name" label="连接显示名（备注）" rules={[{ required: true }]}>
            <Input placeholder="例如 本地 SQLite 或 实验室 MySQL" />
          </Form.Item>
          <Form.Item name="host" label="主机名" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="port" label="端口" rules={[{ required: true }]}>
            <InputNumber min={1} max={65535} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="username" label="用户名" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="password" label="密码">
            <Input.Password placeholder="无密码可留空" autoComplete="new-password" />
          </Form.Item>
          <Form.Item
            name="database"
            label="MySQL 库名"
            rules={[{ required: true, message: '请填写已在 MySQL 中创建的数据库名' }]}
            extra="请先在 MySQL 中执行 CREATE DATABASE 库名 CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
          >
            <Input placeholder="例如 course_grading 或 mxr" />
          </Form.Item>
          <Space wrap>
            <Button type="primary" icon={<ApiOutlined />} loading={testing} onClick={onTest}>
              测试连接
            </Button>
            <Button type="default" icon={<SaveOutlined />} loading={loading} onClick={onSave}>
              保存并重启
            </Button>
          </Space>
        </Form>
      </Card>
    </div>
  )
}

export default DatabaseConfig
