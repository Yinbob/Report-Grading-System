import React, { useState, useEffect } from 'react'
import { Card, Form, Input, Button, Select, InputNumber, Switch, message, Space, Alert, Descriptions, Tag, Table, Modal, Popconfirm, AutoComplete } from 'antd'
import { SaveOutlined, ApiOutlined, DeleteOutlined, ReloadOutlined, PlusOutlined, CheckOutlined } from '@ant-design/icons'
import api, { getErrorMessage } from '../../services/api'
import PageHeader from '../../components/PageHeader'

const { Option } = Select
const { TextArea } = Input

// 预定义的模型提供商配置
const PROVIDER_PRESETS = {
  DeepSeek: {
    api_base: 'https://api.deepseek.com',
    models: ['deepseek-chat', 'deepseek-coder'],
    provider_name: 'DeepSeek'
  },
  OpenAI: {
    api_base: 'https://api.openai.com',
    models: ['gpt-4', 'gpt-4-turbo', 'gpt-3.5-turbo'],
    provider_name: 'OpenAI'
  },
  ZhipuAI: {
    api_base: 'https://open.bigmodel.cn/api/paas/v4',
    models: ['GLM-4', 'GLM-4-Flash', 'GLM-4.6V-Flash'],
    provider_name: '智谱AI'
  },
  Alibaba: {
    api_base: 'https://dashscope.aliyuncs.com',
    models: ['qwen-turbo', 'qwen-plus', 'qwen-max'],
    provider_name: '阿里云通义千问'
  },
  Custom: {
    api_base: '',
    models: [],
    provider_name: '自定义'
  }
}

const PROVIDER_OPTIONS = [
  { value: 'DeepSeek', label: 'DeepSeek（推荐）' },
  { value: 'OpenAI', label: 'OpenAI' },
  { value: '智谱AI', label: '智谱AI (GLM)' },
  { value: '阿里云通义千问', label: '阿里云通义千问' },
  { value: '自定义', label: '自定义' }
]

const getProviderKeyByDisplayName = (name) => {
  if (!name) return 'Custom'
  const key = Object.keys(PROVIDER_PRESETS).find(
    k => PROVIDER_PRESETS[k].provider_name === name
  )
  return key || 'Custom'
}

const LLMConfig = () => {
  const [form] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [testing, setTesting] = useState(false)
  const [configs, setConfigs] = useState([])
  const [activeConfig, setActiveConfig] = useState(null)
  const [selectedProvider, setSelectedProvider] = useState('DeepSeek')
  const [modalVisible, setModalVisible] = useState(false)
  const [editingConfig, setEditingConfig] = useState(null)

  useEffect(() => {
    loadConfigs()
  }, [])

  const loadConfigs = async () => {
    try {
      const response = await api.get('/llm-config')
      const configsList = response.data.configs || []
      setConfigs(configsList)
      
      // Find active config
      const active = configsList.find(c => c.is_active)
      setActiveConfig(active)
      
      // If editing, set form values
      if (editingConfig) {
        const config = configsList.find(c => c.id === editingConfig.id)
        if (config) {
          setFormValues(config)
        }
      }
    } catch (error) {
      if (error.response?.status === 404) {
        setConfigs([])
        setActiveConfig(null)
      } else {
        message.error('加载配置失败：' + getErrorMessage(error))
      }
    }
  }

  const setFormValues = (config) => {
    form.setFieldsValue({
      config_name: config.config_name || '',
      api_key: config.api_key || '',  // API key is already masked from backend
      api_base: config.api_base,
      model: config.model,
      timeout: config.timeout,
      max_retries: config.max_retries,
      provider_name: config.provider_name,
      is_active: config.is_active
    })
    setSelectedProvider(getProviderKeyByDisplayName(config.provider_name) || 'DeepSeek')
  }

  const setDefaultValues = () => {
    const preset = PROVIDER_PRESETS[selectedProvider]
    form.setFieldsValue({
      config_name: `${preset.provider_name}配置`,
      api_base: preset.api_base,
      provider_name: preset.provider_name,
      model: preset.models[0] || '',
      timeout: 60,
      max_retries: 3,
      is_active: true
    })
  }

  const handleTest = async () => {
    try {
      const values = await form.validateFields(['api_key', 'api_base', 'model'])
      setTesting(true)

      // If API key is masked (starts with ••••), we need to get the real one
      if (values.api_key && values.api_key.startsWith('••••')) {
        message.warning('请重新输入完整的 API Key 进行测试')
        setTesting(false)
        return
      }

      const testData = {
        api_key: values.api_key,
        api_base: values.api_base,
        model: values.model,
        timeout: values.timeout || 60,
        max_retries: values.max_retries || 3
      }

      const response = await api.post('/llm-config/test', testData)
      
      if (response.data.success) {
        message.success(response.data.message)
      } else {
        message.error(response.data.message)
      }
    } catch (error) {
      if (error.errorFields) {
        message.error('请先填写必填项')
      } else {
        message.error('测试失败：' + (error.response?.data?.message || getErrorMessage(error)))
      }
    } finally {
      setTesting(false)
    }
  }

  const handleSubmit = async () => {
    try {
      const values = await form.validateFields()
      setLoading(true)

      // If api_key is masked (starts with ••••), don't send it (keep existing)
      const submitData = { ...values }
      if (submitData.api_key && submitData.api_key.startsWith('••••') && editingConfig) {
        delete submitData.api_key
      }
      
      // If creating new config, api_key is required
      if (!editingConfig && (!submitData.api_key || submitData.api_key.startsWith('••••'))) {
        message.error('创建配置时，API Key 是必填项')
        setLoading(false)
        return
      }

      if (editingConfig) {
        // Update existing config
        await api.put(`/llm-config/${editingConfig.id}`, submitData)
        message.success('配置更新成功')
      } else {
        // Create new config
        if (!submitData.api_key || submitData.api_key === '••••••••') {
          message.error('请填写 API Key')
          setLoading(false)
          return
        }
        await api.post('/llm-config', submitData)
        message.success('配置创建成功')
      }

      setModalVisible(false)
      setEditingConfig(null)
      form.resetFields()
      await loadConfigs()
    } catch (error) {
      message.error('保存失败：' + getErrorMessage(error))
    } finally {
      setLoading(false)
    }
  }

  const handleDelete = async (configId) => {
    try {
      await api.delete(`/llm-config/${configId}`)
      message.success('配置已删除')
      await loadConfigs()
    } catch (error) {
      message.error('删除失败：' + getErrorMessage(error))
    }
  }

  const handleActivate = async (configId) => {
    try {
      await api.post(`/llm-config/${configId}/activate`)
      message.success('配置已激活')
      await loadConfigs()
    } catch (error) {
      message.error('激活失败：' + getErrorMessage(error))
    }
  }

  const handleEdit = (config) => {
    setEditingConfig(config)
    setFormValues(config)
    setModalVisible(true)
  }

  const handleAdd = () => {
    setEditingConfig(null)
    form.resetFields()
    setDefaultValues()
    setModalVisible(true)
  }

  const getModelOptions = () => {
    if (selectedProvider === 'Custom') {
      return []
    }
    return PROVIDER_PRESETS[selectedProvider]?.models || []
  }

  const columns = [
    {
      title: '配置名称',
      dataIndex: 'config_name',
      key: 'config_name',
    },
    {
      title: '提供商',
      dataIndex: 'provider_name',
      key: 'provider_name',
    },
    {
      title: '模型',
      dataIndex: 'model',
      key: 'model',
    },
    {
      title: 'API Base',
      dataIndex: 'api_base',
      key: 'api_base',
      ellipsis: true,
    },
    {
      title: '状态',
      key: 'is_active',
      render: (_, record) => (
        <Tag color={record.is_active ? 'green' : 'default'}>
          {record.is_active ? '已激活' : '未激活'}
        </Tag>
      ),
    },
    {
      title: '操作',
      key: 'action',
      render: (_, record) => (
        <Space>
          {!record.is_active && (
            <Button
              type="link"
              size="small"
              icon={<CheckOutlined />}
              onClick={() => handleActivate(record.id)}
            >
              激活
            </Button>
          )}
          <Button
            type="link"
            size="small"
            onClick={() => handleEdit(record)}
          >
            编辑
          </Button>
          <Popconfirm
            title="确定要删除这个配置吗？"
            onConfirm={() => handleDelete(record.id)}
            okText="确定"
            cancelText="取消"
          >
            <Button type="link" danger size="small">
              删除
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ]

  return (
    <div>
      <Card
        title="大模型配置管理"
        extra={
          <Space>
            <Button icon={<ReloadOutlined />} onClick={loadConfigs}>
              刷新
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={handleAdd}>
              新建配置
            </Button>
          </Space>
        }
      >
        <Alert
          message="配置说明"
          description="您可以创建多个大模型配置，但只能激活一个。激活的配置将用于自动批改功能。"
          type="info"
          showIcon
          style={{ marginBottom: 24 }}
        />

        {activeConfig && (
          <Card size="small" style={{ marginBottom: 24, backgroundColor: 'var(--color-success-bg, #f6ffed)' }}>
            <Descriptions column={2} bordered size="small">
              <Descriptions.Item label="当前激活配置">{activeConfig.config_name}</Descriptions.Item>
              <Descriptions.Item label="提供商">{activeConfig.provider_name}</Descriptions.Item>
              <Descriptions.Item label="模型">{activeConfig.model}</Descriptions.Item>
              <Descriptions.Item label="API Base">{activeConfig.api_base}</Descriptions.Item>
              <Descriptions.Item label="超时时间">{activeConfig.timeout}秒</Descriptions.Item>
              <Descriptions.Item label="最大重试">{activeConfig.max_retries}次</Descriptions.Item>
            </Descriptions>
          </Card>
        )}

        <Table
          columns={columns}
          dataSource={configs}
          rowKey="id"
          pagination={false}
          locale={{ emptyText: '暂无配置，请点击"新建配置"创建' }}
        />
      </Card>

      <Modal
        title={editingConfig ? '编辑配置' : '新建配置'}
        open={modalVisible}
        onOk={handleSubmit}
        onCancel={() => {
          setModalVisible(false)
          setEditingConfig(null)
          form.resetFields()
        }}
        okText="保存"
        cancelText="取消"
        width={600}
        confirmLoading={loading}
      >
        <Form
          form={form}
          layout="vertical"
        >
          <Form.Item
            label="配置名称"
            name="config_name"
            rules={[{ required: true, message: '请输入配置名称' }]}
          >
            <Input placeholder="例如：DeepSeek配置、OpenAI配置" />
          </Form.Item>

          <Form.Item
            label="模型提供商"
            name="provider_name"
            rules={[{ required: true, message: '请选择或输入提供商' }]}
          >
            <AutoComplete
              options={PROVIDER_OPTIONS}
              placeholder="选择或输入模型提供商"
              filterOption={(inputValue, option) =>
                (option?.label ?? '').toString().toLowerCase().includes(inputValue.toLowerCase())
              }
              onSelect={(value) => {
                const key = getProviderKeyByDisplayName(value)
                setSelectedProvider(key)
                const preset = PROVIDER_PRESETS[key]
                if (preset) {
                  form.setFieldsValue({
                    provider_name: preset.provider_name,
                    api_base: preset.api_base,
                    model: preset.models[0] || ''
                  })
                } else {
                  form.setFieldsValue({ provider_name: value })
                }
              }}
              onChange={(value) => {
                const key = getProviderKeyByDisplayName(value)
                setSelectedProvider(key || 'Custom')
              }}
            />
          </Form.Item>

          <Form.Item
            label="API Key"
            name="api_key"
            rules={[{ required: !editingConfig, message: '请输入 API Key' }]}
            extra={editingConfig ? "留空则保持原有 API Key 不变" : "您的 API Key 将被安全存储，仅用于批改功能"}
          >
            <Input.Password
              placeholder="sk-..."
              autoComplete="new-password"
            />
          </Form.Item>

          <Form.Item
            label="API Base URL"
            name="api_base"
            rules={[{ required: true, message: '请输入 API Base URL' }]}
            extra="API 端点地址，通常以 https:// 开头"
          >
            <Input placeholder="https://api.deepseek.com" />
          </Form.Item>

          <Form.Item
            label="模型名称"
            name="model"
            rules={[{ required: true, message: '请输入模型名称' }]}
            extra="可从列表选择或直接输入模型名称"
          >
            <AutoComplete
              options={getModelOptions().map(m => ({ value: m, label: m }))}
              placeholder="选择或输入模型名称，如 deepseek-chat、gpt-4"
              filterOption={(inputValue, option) =>
                (option?.value ?? '').toString().toLowerCase().includes(inputValue.toLowerCase())
              }
            />
          </Form.Item>

          <Form.Item
            label="超时时间（秒）"
            name="timeout"
            rules={[{ required: true, message: '请输入超时时间' }]}
            initialValue={60}
          >
            <InputNumber min={10} max={300} style={{ width: '100%' }} />
          </Form.Item>

          <Form.Item
            label="最大重试次数"
            name="max_retries"
            rules={[{ required: true, message: '请输入最大重试次数' }]}
            initialValue={3}
          >
            <InputNumber min={1} max={10} style={{ width: '100%' }} />
          </Form.Item>

          <Form.Item
            label="激活配置"
            name="is_active"
            valuePropName="checked"
            initialValue={true}
            extra="激活此配置将自动取消激活其他配置"
          >
            <Switch />
          </Form.Item>

          <Form.Item>
            <Button
              icon={<ApiOutlined />}
              onClick={handleTest}
              loading={testing}
            >
              测试连接
            </Button>
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}

export default LLMConfig
