import React, { useState, useEffect } from 'react'
import {
  Table,
  Button,
  Upload,
  Modal,
  Form,
  Input,
  InputNumber,
  message,
  Space,
  Card,
  Descriptions,
  Tag,
  Select,
  Popconfirm,
  Row,
  Col,
  Divider,
  Tooltip,
  Badge
} from 'antd'
import {
  UploadOutlined,
  DeleteOutlined,
  EditOutlined,
  EyeOutlined,
  DownloadOutlined,
  FileTextOutlined,
  SearchOutlined,
  ReloadOutlined,
  FileWordOutlined
} from '@ant-design/icons'
import api from '../../services/api'
import { useNavigate } from 'react-router-dom'

const { Search } = Input
const { TextArea } = Input

const DocumentManagement = () => {
  const navigate = useNavigate()
  const [documents, setDocuments] = useState([])
  const [loading, setLoading] = useState(false)
  const [total, setTotal] = useState(0)
  const [pagination, setPagination] = useState({
    current: 1,
    pageSize: 10,
    total: 0
  })
  const [filters, setFilters] = useState({
    course_name: null,
    search: null
  })
  const [selectedRowKeys, setSelectedRowKeys] = useState([])
  const [editModalVisible, setEditModalVisible] = useState(false)
  const [viewModalVisible, setViewModalVisible] = useState(false)
  const [currentDocument, setCurrentDocument] = useState(null)
  const [form] = Form.useForm()
  const [uploading, setUploading] = useState(false)
  const [previewHtml, setPreviewHtml] = useState('')

  useEffect(() => {
    loadDocuments()
  }, [pagination.current, pagination.pageSize, filters])

  const loadDocuments = async () => {
    try {
      setLoading(true)
      const params = {
        skip: (pagination.current - 1) * pagination.pageSize,
        limit: pagination.pageSize,
        ...filters
      }
      const response = await api.get('/files/teacher', { params })
      setDocuments(response.data.documents || [])
      setTotal(response.data.total || 0)
      setPagination(prev => ({ ...prev, total: response.data.total || 0 }))
    } catch (error) {
      console.error('加载文档失败:', error)
      message.error('加载文档失败')
    } finally {
      setLoading(false)
    }
  }

  const handleUpload = async (file) => {
    try {
      setUploading(true)
      const formData = new FormData()
      formData.append('file', file)
      
      await api.post('/files/teacher/upload', formData, {
        headers: { 'Content-Type': 'multipart/form-data' }
      })
      
      message.success('上传成功')
      loadDocuments()
    } catch (error) {
      console.error('上传失败:', error)
      message.error(error.response?.data?.detail || '上传失败')
    } finally {
      setUploading(false)
    }
    return false
  }

  const handleDelete = async (id) => {
    try {
      await api.delete(`/files/teacher/${id}`)
      message.success('删除成功')
      loadDocuments()
    } catch (error) {
      console.error('删除失败:', error)
      message.error('删除失败')
    }
  }

  const handleBatchDelete = async () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请选择要删除的文档')
      return
    }
    
    try {
      await Promise.all(
        selectedRowKeys.map(id => api.delete(`/files/teacher/${id}`))
      )
      message.success(`成功删除 ${selectedRowKeys.length} 个文档`)
      setSelectedRowKeys([])
      loadDocuments()
    } catch (error) {
      console.error('批量删除失败:', error)
      message.error('批量删除失败')
    }
  }

  const handleEdit = (record) => {
    setCurrentDocument(record)
    form.setFieldsValue({
      title: record.title,
      author: record.author,
      student_name: record.student_name,
      student_id: record.student_id,
      course_name: record.course_name,
      page_count: record.page_count,
      word_count: record.word_count
    })
    setEditModalVisible(true)
  }

  const handleEditSubmit = async (values) => {
    try {
      await api.put(`/files/teacher/${currentDocument.id}`, values)
      message.success('更新成功')
      setEditModalVisible(false)
      loadDocuments()
    } catch (error) {
      console.error('更新失败:', error)
      message.error('更新失败')
    }
  }

  const handleView = async (record) => {
    setCurrentDocument(record)
    try {
      const response = await fetch(`/api/document/teacher/${record.id}/preview`, {
        headers: {
          'Authorization': `Bearer ${sessionStorage.getItem('token')}`
        }
      })
      if (response.ok) {
        const html = await response.text()
        setPreviewHtml(html)
      }
    } catch (error) {
      console.error('加载预览失败:', error)
    }
    setViewModalVisible(true)
  }

  const handleDownload = async (record) => {
    try {
      const response = await api.get(`/files/teacher/${record.id}/download`, {
        responseType: 'blob'
      })
      const url = window.URL.createObjectURL(new Blob([response.data]))
      const link = document.createElement('a')
      link.href = url
      link.setAttribute('download', record.filename)
      document.body.appendChild(link)
      link.click()
      link.remove()
      message.success('下载成功')
    } catch (error) {
      console.error('下载失败:', error)
      message.error('下载失败')
    }
  }

  const handleStartGrading = (record) => {
    // 跳转到批改工作区，使用文档ID
    navigate(`/teacher/grading/document/${record.id}`)
  }

  const columns = [
    {
      title: '文件名',
      dataIndex: 'filename',
      key: 'filename',
      width: 250,
      ellipsis: true,
      render: (text, record) => (
        <Space>
          <FileWordOutlined style={{ color: '#1890ff' }} />
          <Tooltip title={text}>
            <span>{text}</span>
          </Tooltip>
        </Space>
      )
    },
    {
      title: '标题',
      dataIndex: 'title',
      key: 'title',
      width: 200,
      ellipsis: true
    },
    {
      title: '作者',
      dataIndex: 'author',
      key: 'author',
      width: 120
    },
    {
      title: '课程',
      dataIndex: 'course_name',
      key: 'course_name',
      width: 120,
      render: (text) => text ? <Tag color="blue">{text}</Tag> : '-'
    },
    {
      title: '页数',
      dataIndex: 'page_count',
      key: 'page_count',
      width: 80,
      render: (text) => text || '-'
    },
    {
      title: '字数',
      dataIndex: 'word_count',
      key: 'word_count',
      width: 100,
      render: (text) => text ? `${text.toLocaleString()}` : '-'
    },
    {
      title: '上传时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 180,
      render: (text) => text ? new Date(text).toLocaleString('zh-CN') : '-'
    },
    {
      title: '操作',
      key: 'action',
      width: 280,
      fixed: 'right',
      render: (_, record) => (
        <Space size="small">
          <Tooltip title="预览">
            <Button
              type="link"
              icon={<EyeOutlined />}
              onClick={() => handleView(record)}
              size="small"
            />
          </Tooltip>
          <Tooltip title="下载">
            <Button
              type="link"
              icon={<DownloadOutlined />}
              onClick={() => handleDownload(record)}
              size="small"
            />
          </Tooltip>
          <Tooltip title="开始批改">
            <Button
              type="link"
              icon={<EditOutlined />}
              onClick={() => handleStartGrading(record)}
              size="small"
            >
              批改
            </Button>
          </Tooltip>
          <Tooltip title="编辑元数据">
            <Button
              type="link"
              icon={<EditOutlined />}
              onClick={() => handleEdit(record)}
              size="small"
            />
          </Tooltip>
          <Popconfirm
            title="确定要删除这个文档吗？"
            onConfirm={() => handleDelete(record.id)}
            okText="确定"
            cancelText="取消"
          >
            <Tooltip title="删除">
              <Button
                type="link"
                danger
                icon={<DeleteOutlined />}
                size="small"
              />
            </Tooltip>
          </Popconfirm>
        </Space>
      )
    }
  ]

  const rowSelection = {
    selectedRowKeys,
    onChange: setSelectedRowKeys
  }

  return (
    <div>
      <Card>
        <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h2 style={{ margin: 0 }}>
            <FileTextOutlined /> 文档管理
          </h2>
          <Space>
            <Upload
              beforeUpload={handleUpload}
              showUploadList={false}
              disabled={uploading}
            >
              <Button
                type="primary"
                icon={<UploadOutlined />}
                loading={uploading}
              >
                上传文档
              </Button>
            </Upload>
            {selectedRowKeys.length > 0 && (
              <Popconfirm
                title={`确定要删除选中的 ${selectedRowKeys.length} 个文档吗？`}
                onConfirm={handleBatchDelete}
                okText="确定"
                cancelText="取消"
              >
                <Button danger icon={<DeleteOutlined />}>
                  批量删除 ({selectedRowKeys.length})
                </Button>
              </Popconfirm>
            )}
            <Button icon={<ReloadOutlined />} onClick={loadDocuments}>
              刷新
            </Button>
          </Space>
        </div>

        <Row gutter={16} style={{ marginBottom: 16 }}>
          <Col span={8}>
            <Search
              placeholder="搜索文件名、标题、作者"
              allowClear
              onSearch={(value) => {
                setFilters(prev => ({ ...prev, search: value || null }))
                setPagination(prev => ({ ...prev, current: 1 }))
              }}
              style={{ width: '100%' }}
            />
          </Col>
          <Col span={6}>
            <Select
              placeholder="筛选课程"
              allowClear
              style={{ width: '100%' }}
              onChange={(value) => {
                setFilters(prev => ({ ...prev, course_name: value || null }))
                setPagination(prev => ({ ...prev, current: 1 }))
              }}
            >
              {/* 可以从API获取课程列表 */}
            </Select>
          </Col>
        </Row>

        <Table
          columns={columns}
          dataSource={documents}
          loading={loading}
          rowKey="id"
          rowSelection={rowSelection}
          pagination={{
            ...pagination,
            showSizeChanger: true,
            showTotal: (total) => `共 ${total} 条记录`,
            onChange: (page, pageSize) => {
              setPagination(prev => ({ ...prev, current: page, pageSize }))
            }
          }}
          scroll={{ x: 1400 }}
        />
      </Card>

      {/* 编辑元数据模态框 */}
      <Modal
        title="编辑文档元数据"
        open={editModalVisible}
        onCancel={() => {
          setEditModalVisible(false)
          form.resetFields()
        }}
        onOk={() => form.submit()}
        width={600}
      >
        <Form
          form={form}
          layout="vertical"
          onFinish={handleEditSubmit}
        >
          <Form.Item
            name="title"
            label="标题"
          >
            <Input placeholder="报告标题" />
          </Form.Item>
          <Form.Item
            name="author"
            label="作者"
          >
            <Input placeholder="作者姓名" />
          </Form.Item>
          <Form.Item
            name="student_name"
            label="学生姓名"
          >
            <Input placeholder="学生姓名" />
          </Form.Item>
          <Form.Item
            name="student_id"
            label="学号"
          >
            <Input placeholder="学号" />
          </Form.Item>
          <Form.Item
            name="course_name"
            label="课程名称"
          >
            <Input placeholder="课程名称" />
          </Form.Item>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item
                name="page_count"
                label="页数"
              >
                <InputNumber min={0} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item
                name="word_count"
                label="字数"
              >
                <InputNumber min={0} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
        </Form>
      </Modal>

      {/* 预览模态框 */}
      <Modal
        title={`文档预览 - ${currentDocument?.filename}`}
        open={viewModalVisible}
        onCancel={() => {
          setViewModalVisible(false)
          setPreviewHtml('')
        }}
        footer={null}
        width="90%"
        style={{ top: 20 }}
      >
        {previewHtml ? (
          <iframe
            srcDoc={previewHtml}
            style={{ width: '100%', height: '80vh', border: 'none' }}
            title="文档预览"
          />
        ) : (
          <div style={{ textAlign: 'center', padding: '40px' }}>
            <p>正在加载预览...</p>
          </div>
        )}
      </Modal>
    </div>
  )
}

export default DocumentManagement

