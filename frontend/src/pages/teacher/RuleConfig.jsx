import React, { useState, useEffect } from 'react'
import { Table, Button, Modal, Form, Input, InputNumber, Switch, message, Space, Upload, Card, Descriptions, Tag, Select, Alert, Popconfirm, Tooltip } from 'antd'
import { PlusOutlined, ExperimentOutlined, UploadOutlined, FileTextOutlined, DeleteOutlined, EditOutlined, ArrowUpOutlined, ArrowDownOutlined } from '@ant-design/icons'
import api from '../../services/api'

const RuleConfig = () => {
  const [rules, setRules] = useState([])
  const [loading, setLoading] = useState(true)
  const [modalVisible, setModalVisible] = useState(false)
  const [editingRule, setEditingRule] = useState(null)
  const [form] = Form.useForm()
  const [testModalVisible, setTestModalVisible] = useState(false)
  const [testingRule, setTestingRule] = useState(null)
  const [testResult, setTestResult] = useState(null)
  const [testLoading, setTestLoading] = useState(false)
  const [extractLoading, setExtractLoading] = useState(false)
  const [extractModalVisible, setExtractModalVisible] = useState(false)
  const [extractedRules, setExtractedRules] = useState([])
  const [selectedRuleIndex, setSelectedRuleIndex] = useState(0)

  useEffect(() => {
    loadRules()
  }, [])

  const loadRules = async () => {
    try {
      const response = await api.get('/grading-rules')
      setRules(Array.isArray(response.data) ? response.data : [])
    } catch (error) {
      console.error('Failed to load rules:', error)
      setRules([])
    } finally {
      setLoading(false)
    }
  }

  const handleSubmit = async (values) => {
    try {
      if (editingRule) {
        await api.put(`/grading-rules/${editingRule.id}`, values)
        message.success('更新成功')
      } else {
        await api.post('/grading-rules', values)
        message.success('创建成功')
      }
      handleModalCancel()
      loadRules()
    } catch (error) {
      message.error(editingRule ? '更新失败' : '创建失败')
    }
  }

  const handleToggle = async (id, isActive) => {
    try {
      await api.put(`/grading-rules/${id}/activate`, null, {
        params: { is_active: !isActive }
      })
      message.success('更新成功')
      loadRules()
    } catch (error) {
      message.error('更新失败')
    }
  }

  const handleEdit = (record) => {
    setEditingRule(record)
    form.setFieldsValue(record)
    setModalVisible(true)
  }

  const handleDelete = async (id) => {
    try {
      await api.delete(`/grading-rules/${id}`)
      message.success('删除成功')
      loadRules()
    } catch (error) {
      message.error('删除失败')
    }
  }

  const handleModalOk = () => {
    form.submit()
  }

  const handleModalCancel = () => {
    setModalVisible(false)
    setEditingRule(null)
    form.resetFields()
  }

  const handleTest = (record) => {
    setTestingRule(record)
    setTestResult(null)  // 清空之前的结果
    setTestModalVisible(true)
  }

  const handleTestSubmit = async (file) => {
    if (!testingRule) return false
    
    try {
      setTestLoading(true)
      setTestResult(null)  // 开始新的测试时清空之前的结果
      const formData = new FormData()
      formData.append('file', file)
      
      const response = await api.post(`/grading-rules/${testingRule.id}/test`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' }
      })
      
      setTestResult(response.data)
      if (response.data.success) {
        message.success('测试完成')
      } else {
        message.warning(response.data.message)
      }
    } catch (error) {
      message.error('测试失败：' + (error.response?.data?.detail || '未知错误'))
      setTestResult(null)  // 失败时也清空结果
    } finally {
      setTestLoading(false)
    }
    
    return false
  }

  const handlePriorityChange = async (id, newPriority) => {
    try {
      await api.put(`/grading-rules/${id}`, { priority: newPriority })
      message.success('优先级更新成功')
      loadRules()
    } catch (error) {
      console.error('更新优先级失败:', error)
      message.error('更新优先级失败')
    }
  }

  const handleBatchPriorityUpdate = async () => {
    try {
      const updates = rules.map((rule, index) => ({
        id: rule.id,
        priority: rules.length - index  // 按当前顺序设置优先级
      }))
      await api.put('/grading-rules/batch-update-priority', updates)
      message.success('批量更新优先级成功')
      loadRules()
    } catch (error) {
      console.error('批量更新优先级失败:', error)
      message.error('批量更新优先级失败')
    }
  }

  const handleMoveUp = async (index) => {
    if (index === 0) return
    const newRules = [...rules]
    const temp = newRules[index]
    newRules[index] = newRules[index - 1]
    newRules[index - 1] = temp
    
    const updates = newRules.map((rule, idx) => ({
      id: rule.id,
      priority: newRules.length - idx
    }))
    
    try {
      await api.put('/grading-rules/batch-update-priority', updates)
      message.success('顺序调整成功')
      loadRules()
    } catch (error) {
      console.error('调整顺序失败:', error)
      message.error('调整顺序失败')
    }
  }

  const handleMoveDown = async (index) => {
    if (index === rules.length - 1) return
    const newRules = [...rules]
    const temp = newRules[index]
    newRules[index] = newRules[index + 1]
    newRules[index + 1] = temp
    
    const updates = newRules.map((rule, idx) => ({
      id: rule.id,
      priority: newRules.length - idx
    }))
    
    try {
      await api.put('/grading-rules/batch-update-priority', updates)
      message.success('顺序调整成功')
      loadRules()
    } catch (error) {
      console.error('调整顺序失败:', error)
      message.error('调整顺序失败')
    }
  }

  const columns = [
    {
      title: '优先级',
      key: 'priority',
      width: 120,
      render: (_, record, index) => (
        <Space>
          <Button
            type="text"
            icon={<ArrowUpOutlined />}
            size="small"
            disabled={index === 0}
            onClick={() => handleMoveUp(index)}
          />
          <InputNumber
            min={0}
            value={record.priority}
            onChange={(value) => handlePriorityChange(record.id, value)}
            style={{ width: 80 }}
            size="small"
          />
          <Button
            type="text"
            icon={<ArrowDownOutlined />}
            size="small"
            disabled={index === rules.length - 1}
            onClick={() => handleMoveDown(index)}
          />
        </Space>
      ),
    },
    {
      title: '规则名称',
      dataIndex: 'name',
      key: 'name',
    },
    {
      title: '章节类型',
      dataIndex: 'section_type',
      key: 'section_type',
    },
    {
      title: '满分',
      dataIndex: 'max_score',
      key: 'max_score',
      render: (value) => <Tag color="blue">{value}</Tag>
    },
    {
      title: '权重',
      dataIndex: 'weight',
      key: 'weight',
      render: (value) => <Tag>{value}</Tag>
    },
    {
      title: '启用状态',
      dataIndex: 'is_active',
      key: 'is_active',
      width: 100,
      render: (isActive, record) => (
        <Switch
          checked={isActive}
          onChange={() => handleToggle(record.id, isActive)}
        />
      ),
    },
    {
      title: '操作',
      key: 'action',
      width: 250,
      render: (_, record) => (
        <Space>
          <Tooltip title="测试规则">
            <Button type="link" icon={<ExperimentOutlined />} onClick={() => handleTest(record)} size="small">
              测试
            </Button>
          </Tooltip>
          <Tooltip title="编辑">
            <Button type="link" icon={<EditOutlined />} onClick={() => handleEdit(record)} size="small">
              编辑
            </Button>
          </Tooltip>
          <Popconfirm
            title="确定要删除这个规则吗？"
            onConfirm={() => handleDelete(record.id)}
            okText="确定"
            cancelText="取消"
          >
            <Tooltip title="删除">
              <Button type="link" danger icon={<DeleteOutlined />} size="small">
                删除
              </Button>
            </Tooltip>
          </Popconfirm>
        </Space>
      ),
    },
  ]

  return (
    <div>
      <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h2>评分规则配置</h2>
        <Space>
          <Button
            icon={<FileTextOutlined />}
            onClick={() => setExtractModalVisible(true)}
          >
            从文件提取规则
          </Button>
          <Button
            onClick={handleBatchPriorityUpdate}
          >
            按当前顺序更新优先级
          </Button>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => setModalVisible(true)}
          >
            创建规则
          </Button>
        </Space>
      </div>

      <Table
        columns={columns}
        dataSource={rules}
        loading={loading}
        rowKey="id"
        pagination={{
          showSizeChanger: true,
          showTotal: (total) => `共 ${total} 条规则`,
        }}
      />

      <Modal
        title={editingRule ? "编辑评分规则" : "创建评分规则"}
        open={modalVisible}
        onCancel={handleModalCancel}
        onOk={handleModalOk}
        width={800}
      >
        <Form form={form} onFinish={handleSubmit} layout="vertical">
          <Form.Item
            name="name"
            label="规则名称"
            rules={[{ required: true }]}
          >
            <Input />
          </Form.Item>
          <Form.Item
            name="course_name"
            label="课程名称"
          >
            <Input placeholder="如：学科前沿" />
          </Form.Item>
          <Form.Item
            name="section_type"
            label="章节类型"
            rules={[{ required: true, message: '请输入章节类型' }]}
            extra="请输入文档中实际的章节名称，例如：专业术语列表、发展历史、相关理论、技术及算法介绍等"
          >
            <Input placeholder="例如：专业术语列表、发展历史、相关理论、技术及算法介绍" />
          </Form.Item>
          <Form.Item
            name="description"
            label="规则描述"
          >
            <Input.TextArea rows={2} placeholder="规则的简要描述" />
          </Form.Item>
          <Form.Item
            name="max_score"
            label="满分"
            rules={[{ required: true }]}
            initialValue={10}
          >
            <InputNumber min={0} max={100} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item
            name="weight"
            label="权重"
            initialValue={1.0}
          >
            <InputNumber min={0} step={0.1} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item
            name="priority"
            label="优先级"
            initialValue={0}
            extra="数字越大优先级越高，用于控制批改时的执行顺序"
          >
            <InputNumber min={0} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item
            name="prompt_template"
            label="提示词模板"
            rules={[{ required: true }]}
          >
            <Input.TextArea rows={10} placeholder="输入提示词模板，可使用变量如 {{section_content}}, {{student_name}} 等" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={`测试规则：${testingRule?.name || ''} (${testingRule?.section_type || ''})`}
        open={testModalVisible}
        onCancel={() => {
          setTestModalVisible(false)
          setTestingRule(null)
          setTestResult(null)
        }}
        footer={null}
        width={800}
      >
        <div style={{ marginBottom: 16 }}>
          <Upload
            beforeUpload={handleTestSubmit}
            maxCount={1}
            disabled={testLoading}
          >
            <Button icon={<ExperimentOutlined />} loading={testLoading}>
              上传测试文档
            </Button>
          </Upload>
          <div style={{ marginTop: 8, color: '#999' }}>
            上传一个测试文档来测试规则效果
          </div>
        </div>

        {testResult && (
          <Card>
            {testResult.success ? (
              <div>
                <Descriptions column={1} bordered size="small" style={{ marginBottom: 16 }}>
                  <Descriptions.Item label="章节类型">{testResult.result.section_type}</Descriptions.Item>
                  <Descriptions.Item label="满分">{testResult.result.max_score}</Descriptions.Item>
                  <Descriptions.Item label="计算得分">
                    <Tag color="blue" style={{ fontSize: '16px' }}>
                      {testResult.result.calculated_score}
                    </Tag>
                  </Descriptions.Item>
                </Descriptions>
                
                {testResult.result.llm_response && (
                  <div>
                    <h4>LLM响应：</h4>
                    <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, maxHeight: 300, overflow: 'auto' }}>
                      {JSON.stringify(testResult.result.llm_response, null, 2)}
                    </pre>
                  </div>
                )}
                
                {testResult.result.section_content_preview && (
                  <div style={{ marginTop: 16 }}>
                    <h4>章节内容预览（章节类型: {testResult.result.section_type}）：</h4>
                    <div style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, maxHeight: 200, overflow: 'auto', whiteSpace: 'pre-wrap' }}>
                      {testResult.result.section_content_preview}
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div style={{ color: 'red' }}>
                {testResult.message}
              </div>
            )}
          </Card>
        )}
      </Modal>

      <Modal
        title="从文件提取评分规则"
        open={extractModalVisible}
        onCancel={() => {
          setExtractModalVisible(false)
          setExtractedRules([])
          setSelectedRuleIndex(0)
        }}
        footer={null}
        width={900}
      >
        <div style={{ marginBottom: 16 }}>
          <Upload
            beforeUpload={async (file) => {
              try {
                setExtractLoading(true)
                const formData = new FormData()
                formData.append('file', file)
                
                const response = await api.post('/grading-rules/extract-from-file', formData, {
                  headers: { 'Content-Type': 'multipart/form-data' }
                })
                
                if (response.data.success) {
                  setExtractedRules(response.data.rules || [])
                  if (response.data.rules && response.data.rules.length > 0) {
                    // 自动填充第一个规则到表单
                    const firstRule = response.data.rules[0]
                    form.setFieldsValue({
                      name: firstRule.name,
                      section_type: firstRule.section_type,
                      max_score: firstRule.max_score,
                      weight: firstRule.weight,
                      description: firstRule.description,
                      prompt_template: firstRule.prompt_template,
                      course_name: response.data.course_name || firstRule.course_name
                    })
                    message.success(`成功提取 ${response.data.rules.length} 条规则`)
                  }
                } else {
                  message.error(response.data.message || '提取失败')
                }
              } catch (error) {
                console.error('提取规则失败:', error)
                const errorMessage = error.response?.data?.detail || 
                                   error.response?.data?.message || 
                                   error.message || 
                                   '未知错误'
                message.error('提取失败：' + errorMessage)
              } finally {
                setExtractLoading(false)
              }
              
              return false
            }}
            maxCount={1}
            disabled={extractLoading}
            showUploadList={false}
          >
            <Button icon={<UploadOutlined />} loading={extractLoading} type="primary">
              上传文件
            </Button>
          </Upload>
          <div style={{ marginTop: 8, color: '#999', fontSize: '12px' }}>
            上传包含评分规则的文件，系统将使用AI自动提取规则信息（支持任意格式）
          </div>
        </div>

        {extractedRules.length > 0 && (
          <div>
            <Alert
              message={`成功提取 ${extractedRules.length} 条评分规则`}
              description="请选择要使用的规则，或逐个查看并编辑后保存"
              type="success"
              style={{ marginBottom: 16 }}
            />
            
            <div style={{ marginBottom: 16 }}>
              <Select
                style={{ width: '100%' }}
                value={selectedRuleIndex}
                onChange={(index) => {
                  setSelectedRuleIndex(index)
                  const rule = extractedRules[index]
                  form.setFieldsValue({
                    name: rule.name,
                    section_type: rule.section_type,
                    max_score: rule.max_score,
                    weight: rule.weight,
                    description: rule.description,
                    prompt_template: rule.prompt_template,
                    course_name: rule.course_name
                  })
                }}
              >
                {extractedRules.map((rule, index) => (
                  <Select.Option key={index} value={index}>
                    {rule.name} ({rule.section_type}) - 满分: {rule.max_score}
                  </Select.Option>
                ))}
              </Select>
            </div>

            {extractedRules[selectedRuleIndex] && (
              <Card title={`规则 ${selectedRuleIndex + 1}/${extractedRules.length}`} size="small">
                <Descriptions column={1} bordered size="small">
                  <Descriptions.Item label="规则名称">
                    {extractedRules[selectedRuleIndex].name}
                  </Descriptions.Item>
                  <Descriptions.Item label="章节类型">
                    {extractedRules[selectedRuleIndex].section_type}
                  </Descriptions.Item>
                  <Descriptions.Item label="满分">
                    {extractedRules[selectedRuleIndex].max_score}
                  </Descriptions.Item>
                  <Descriptions.Item label="权重">
                    {extractedRules[selectedRuleIndex].weight}
                  </Descriptions.Item>
                  {extractedRules[selectedRuleIndex].description && (
                    <Descriptions.Item label="描述">
                      {extractedRules[selectedRuleIndex].description}
                    </Descriptions.Item>
                  )}
                </Descriptions>
                
                <div style={{ marginTop: 16 }}>
                  <strong>提示词模板预览：</strong>
                  <div style={{ 
                    background: '#f5f5f5', 
                    padding: 12, 
                    borderRadius: 4, 
                    maxHeight: 200, 
                    overflow: 'auto',
                    fontSize: '12px',
                    whiteSpace: 'pre-wrap'
                  }}>
                    {extractedRules[selectedRuleIndex].prompt_template}
                  </div>
                </div>
              </Card>
            )}

            <div style={{ marginTop: 16, textAlign: 'right' }}>
              <Space>
                <Button onClick={() => {
                  setExtractModalVisible(false)
                  setExtractedRules([])
                  setSelectedRuleIndex(0)
                }}>
                  取消
                </Button>
                <Button 
                  type="primary"
                  onClick={() => {
                    // 填充当前选中的规则到表单并打开编辑模态框
                    const rule = extractedRules[selectedRuleIndex]
                    form.setFieldsValue({
                      name: rule.name,
                      section_type: rule.section_type,
                      max_score: rule.max_score,
                      weight: rule.weight,
                      description: rule.description,
                      prompt_template: rule.prompt_template,
                      course_name: rule.course_name
                    })
                    setExtractModalVisible(false)
                    setModalVisible(true)
                    setExtractedRules([])
                    setSelectedRuleIndex(0)
                  }}
                >
                  使用此规则并编辑
                </Button>
                <Button 
                  type="primary"
                  onClick={async () => {
                    // 批量创建所有规则
                    try {
                      let successCount = 0
                      let failCount = 0
                      
                      for (const rule of extractedRules) {
                        try {
                          await api.post('/grading-rules', rule)
                          successCount++
                        } catch (error) {
                          console.error('创建规则失败:', error)
                          failCount++
                        }
                      }
                      
                      if (successCount > 0) {
                        message.success(`成功创建 ${successCount} 条规则${failCount > 0 ? `，${failCount} 条失败` : ''}`)
                        loadRules()
                        setExtractModalVisible(false)
                        setExtractedRules([])
                        setSelectedRuleIndex(0)
                      } else {
                        message.error('所有规则创建失败')
                      }
                    } catch (error) {
                      message.error('批量创建失败')
                    }
                  }}
                >
                  批量创建所有规则
                </Button>
              </Space>
            </div>
          </div>
        )}
      </Modal>
    </div>
  )
}

export default RuleConfig

