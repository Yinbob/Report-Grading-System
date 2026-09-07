import React, { useState, useEffect, useRef, useMemo } from 'react'
import { Table, Button, Space, Tag, message, Upload, Modal, Form, Progress, Card, Alert, Popconfirm, Switch, InputNumber, Select, Collapse, Typography, Tooltip } from 'antd'
import { UploadOutlined, DeleteOutlined, ThunderboltOutlined, SettingOutlined, QuestionCircleOutlined } from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import api, { getErrorMessage } from '../../services/api'
import dayjs from 'dayjs'
import { formatApiDateTimeChina } from '../../utils/formatApiDateTime'
import PageHeader from '../../components/PageHeader'
import PollingProgressCard from '../../components/PollingProgressCard'
import EmptyState from '../../components/EmptyState'

const GradingCenter = () => {
  const [loading, setLoading] = useState(true)
  const [uploadModalVisible, setUploadModalVisible] = useState(false)
  const [uploadMode, setUploadMode] = useState('single')
  const [fileList, setFileList] = useState([])
  const [batchUploading, setBatchUploading] = useState(false)
  const [batchProgress, setBatchProgress] = useState({ total: 0, completed: 0, current: '' })
  const [batchResults, setBatchResults] = useState([])
  const [gradingProgress, setGradingProgress] = useState({ total: 0, completed: 0, failed: 0, current: '', taskId: null, isGrading: false }) // 批改进度
  const [selectedRowKeys, setSelectedRowKeys] = useState([])
  const [batchGrading, setBatchGrading] = useState(false)
  const [taskCompletedShown, setTaskCompletedShown] = useState(false) // 防止重复显示完成消息
  const completedMessageShownForTaskRef = useRef(null) // 已弹过完成消息的任务 ID，避免并发两次 completed 响应重复弹窗
  const [form] = Form.useForm()
  const navigate = useNavigate()
  const processingRef = useRef(false) // 防止重复处理
  const uploadTimeoutRef = useRef(null) // 用于延迟处理文件夹上传
  const gradingIntervalRef = useRef(null) // 用于轮询批改进度
  const currentBatchResultIdsRef = useRef(new Set()) // 当前列表中的 batch_result_id，用于判断任务对应记录是否已被删

  // 多轮投票批改配置
  const [voteEnabled, setVoteEnabled] = useState(false)
  const [voteCount, setVoteCount] = useState(3)
  const [modelWeights, setModelWeights] = useState({}) // {config_id: weight}
  const [llmConfigs, setLlmConfigs] = useState([]) // 已配置的 LLM 列表

  // AI评分校准配置
  const [calibrationModalVisible, setCalibrationModalVisible] = useState(false)
  const [calibrationEnabled, setCalibrationEnabled] = useState(false)
  const [scalingFactor, setScalingFactor] = useState(1.0)
  const [minDeductionRate, setMinDeductionRate] = useState(0)
  const [maxScoreCap, setMaxScoreCap] = useState(100)
  const [calibrationSaving, setCalibrationSaving] = useState(false)

  const WEIGHT_OPTIONS = [
    { value: 0.5, label: '0.5' },
    { value: 0.8, label: '0.8' },
    { value: 1.0, label: '1.0（默认）' },
    { value: 1.2, label: '1.2' },
    { value: 1.5, label: '1.5' },
  ]

  // 打开上传弹窗时加载 LLM 配置，初始化默认权重
  useEffect(() => {
    if (uploadModalVisible) {
      api.get('/llm-config').then(res => {
        const configs = Array.isArray(res.data?.configs) ? res.data.configs : []
        setLlmConfigs(configs)
        const defaultWeights = {}
        configs.forEach(c => { defaultWeights[c.id] = 1.0 })
        setModelWeights(defaultWeights)
      }).catch(() => setLlmConfigs([]))
    }
  }, [uploadModalVisible])

  // 加载校准配置
  const loadCalibrationConfig = async () => {
    try {
      const response = await api.get('/grading/calibration-config')
      const data = response.data
      setCalibrationEnabled(data.enabled || false)
      setScalingFactor(data.scaling_factor ?? 1.0)
      setMinDeductionRate(data.min_deduction_rate ?? 0)
      setMaxScoreCap(data.max_score_cap ?? 100)
    } catch {
      // 使用默认值
    }
  }

  // 保存校准配置
  const handleSaveCalibration = async () => {
    setCalibrationSaving(true)
    try {
      await api.post('/grading/calibration-config', {
        enabled: calibrationEnabled,
        scaling_factor: scalingFactor,
        min_deduction_rate: minDeductionRate,
        max_score_cap: maxScoreCap
      })
      message.success('校准配置保存成功')
      setCalibrationModalVisible(false)
    } catch (error) {
      message.error('保存失败：' + getErrorMessage(error))
    } finally {
      setCalibrationSaving(false)
    }
  }

  // 打开校准弹窗时加载最新配置
  const handleOpenCalibrationModal = () => {
    loadCalibrationConfig()
    setCalibrationModalVisible(true)
  }

  // 校准效果预览数据
  const calibrationPreviewData = useMemo(() => {
    const scores = [60, 70, 80, 85, 90, 95, 100]
    return scores.map(original => {
      let calibrated = original * scalingFactor
      if (minDeductionRate > 0) {
        const maxAllowed = 100 * (1 - minDeductionRate)
        calibrated = Math.min(calibrated, maxAllowed)
      }
      calibrated = Math.min(calibrated, maxScoreCap)
      return {
        key: original,
        original,
        calibrated: calibrated.toFixed(1),
        changePercent: ((calibrated - original) / original * 100).toFixed(1)
      }
    })
  }, [scalingFactor, minDeductionRate, maxScoreCap])

  // 批量批改也使用相同的投票配置
  const hasMultiModels = llmConfigs.length >= 2

  useEffect(() => {
    // 顺序执行API调用，避免同时请求导致超时
    const initializePage = async () => {
      await loadBatchResults()
      // 短暂延迟后检查当前批改任务
      setTimeout(() => {
        checkCurrentGradingTask()
      }, 500)
    }

    initializePage()
    loadCalibrationConfig()

    return () => {
      // 清理定时器
      if (gradingIntervalRef.current) {
        clearInterval(gradingIntervalRef.current)
      }
    }
  }, [])

  // 停止批改进度轮询并清空进度（例如用户删除了正在批改的记录）
  const stopGradingProgress = () => {
    if (gradingIntervalRef.current) {
      clearInterval(gradingIntervalRef.current)
      gradingIntervalRef.current = null
    }
    setGradingProgress({ total: 0, completed: 0, failed: 0, current: '', taskId: null, isGrading: false })
  }

  // 检查是否有正在进行的批改任务
  const checkCurrentGradingTask = async () => {
    try {
      const response = await api.get('/grading/current-batch-task')
      const task = response.data

      if (!task) {
        setGradingProgress({ total: 0, completed: 0, failed: 0, current: '', taskId: null, isGrading: false })
        return
      }

      if (task && task.status === 'running') {
        const taskIds = task.submission_ids || []
        if (taskIds.length > 0) {
          const stillExists = taskIds.some(id => currentBatchResultIdsRef.current.has(id))
          if (!stillExists) {
            return
          }
        }
        completedMessageShownForTaskRef.current = null
        if (gradingIntervalRef.current) {
          clearInterval(gradingIntervalRef.current)
          gradingIntervalRef.current = null
        }
        setGradingProgress({
          total: task.total_count,
          completed: task.completed_count,
          failed: task.failed_count,
          current: `正在批改中... (${task.completed_count}/${task.total_count})`,
          taskId: task.id,
          isGrading: true
        })

        gradingIntervalRef.current = setInterval(() => {
          pollGradingProgress(task.id)
        }, 8000)
      } else if (task && (task.status === 'completed' || task.status === 'failed')) {
        setGradingProgress({ total: 0, completed: 0, failed: 0, current: '', taskId: null, isGrading: false })
        setTaskCompletedShown(false)
      }
    } catch (error) {
      message.warning('检查当前批改状态失败：' + getErrorMessage(error, '请稍后刷新页面'))
    }
  }

  // 查询批改进度
  const pollGradingProgress = async (taskId) => {
    try {
      const response = await api.get(`/grading/batch-task/${taskId}`)
      const task = response.data

      // 若任务正在运行，但任务对应的 batch_result 记录已被全部删除，则停止轮询并清空进度
      const taskIds = task.submission_ids || []
      if (task.status === 'running' && taskIds.length > 0) {
        const stillExists = taskIds.some(id => currentBatchResultIdsRef.current.has(id))
        if (!stillExists) {
          if (gradingIntervalRef.current) {
            clearInterval(gradingIntervalRef.current)
            gradingIntervalRef.current = null
          }
          setGradingProgress({ total: 0, completed: 0, failed: 0, current: '', taskId: null, isGrading: false })
          message.info('批改任务对应的记录已删除，已停止进度显示')
          return
        }
      }

      const newProgress = {
        total: task.total_count,
        completed: task.completed_count,
        failed: task.failed_count,
        current: `正在批改中... (${task.completed_count}/${task.total_count})`,
        taskId: taskId,
        isGrading: task.status === 'running'
      }

      setGradingProgress(newProgress)

      // 批改进行中不再按进度刷新列表，仅轮询进度；列表在任务完成或失败时再刷新，减少请求
      // 如果任务完成或失败，停止轮询
      if (task.status === 'completed' || task.status === 'failed') {
        if (gradingIntervalRef.current) {
          clearInterval(gradingIntervalRef.current)
          gradingIntervalRef.current = null
        }
        setGradingProgress(prev => ({ ...prev, isGrading: false }))

        if (completedMessageShownForTaskRef.current === taskId) return
        completedMessageShownForTaskRef.current = taskId

        if (task.status === 'completed') {
          const isReallyCompleted = task.completed_count > 0 &&
                                   (task.completed_count === task.total_count || task.total_count === 0)

          if (!isReallyCompleted) {
            completedMessageShownForTaskRef.current = null
            return
          }
          setTaskCompletedShown(true)
          message.success(`批改完成！成功批改 ${task.completed_count} 个文件${task.failed_count > 0 ? `，失败 ${task.failed_count} 个` : ''}`)

          setTimeout(() => {
            loadBatchResults()
            setTaskCompletedShown(false)
          }, 1000)
        } else if (task.status === 'failed') {
          setTaskCompletedShown(true)
          message.error('批改任务失败，请查看控制台了解详情')

          setTimeout(() => {
            loadBatchResults()
            setTaskCompletedShown(false)
          }, 1000)
        }
      }
      // 任务还在进行中时，不重置完成标志
    } catch (error) {
      console.error('查询批改进度失败:', error)
      // 如果查询失败，停止轮询
      if (gradingIntervalRef.current) {
        clearInterval(gradingIntervalRef.current)
        gradingIntervalRef.current = null
      }
      setGradingProgress(prev => ({ ...prev, isGrading: false }))
    }
  }

  const loadBatchResults = async () => {
    try {
      setLoading(true)
      const results = []

      if (import.meta.env.DEV) {
        console.log('开始加载批改结果...')
      }
      const startTime = Date.now()

      // 获取教师文档和批量批改结果
      const gradingResultsResponse = await api.get('/grading/all-grading-results', {
        timeout: 120000,
      })
      if (import.meta.env.DEV) {
        console.log(`获取批改结果耗时: ${Date.now() - startTime}ms`)
      }
      const gradingResults = Array.isArray(gradingResultsResponse.data) ? gradingResultsResponse.data : []
      results.push(...gradingResults)

      if (import.meta.env.DEV) {
        console.log('加载的批改结果:', results)
        console.log('文档类型统计:', {
          teacher_document: results.filter(r => r.type === 'teacher_document').length,
          batch_result: results.filter(r => r.type === 'batch_result').length,
          total: results.length
        })
      }
      setBatchResults(results)
      currentBatchResultIdsRef.current = new Set(
        results.filter(r => r.batch_result_id).map(r => r.batch_result_id)
      )

      // 注意：批改任务检查已移至 checkCurrentGradingTask() 函数，避免重复检查

    } catch (error) {
      console.error('Failed to load grading results:', error)
      message.error('加载批改列表失败：' + getErrorMessage(error))
      setBatchResults([])
    } finally {
      setLoading(false)
    }
  }

  const handleDelete = async (record) => {
    try {
      // 根据类型调用不同的删除API
      if (record.type === 'teacher_document' && record.document_id) {
        await api.delete(`/files/teacher/${record.document_id}`)
        message.success('文档已删除')
      } else if (record.type === 'batch_result' && record.batch_result_id) {
        await api.delete(`/grading/batch-results/${record.batch_result_id}`)
        message.success('批量批改结果已删除')
      } else {
        message.warning('该类型的文档暂不支持删除')
        return
      }
      stopGradingProgress()
      // 刷新列表
      loadBatchResults()
    } catch (error) {
      console.error('删除失败:', error)
      message.error('删除失败：' + getErrorMessage(error))
    }
  }


  const handleBatchUpload = async (files) => {
    // 防止重复处理
    if (processingRef.current || batchUploading) {
      return
    }

    // 去重：文件夹上传时用 webkitRelativePath 区分不同子目录下的同名文件
    const uniqueFiles = []
    const fileMap = new Map()
    files.forEach(file => {
      const key = file.webkitRelativePath || file.name
      if (!fileMap.has(key)) {
        fileMap.set(key, file)
        uniqueFiles.push(file)
      }
    })

    const wordFiles = uniqueFiles.filter(file => {
      const isLt10M = file.size / 1024 / 1024 < 10
      return isLt10M
    })

    if (wordFiles.length === 0) {
      message.error('未找到符合条件的文件（单个文件不超过10MB）')
      return
    }

    processingRef.current = true
    setBatchUploading(true)
    setBatchProgress({ total: wordFiles.length, completed: 0, current: '准备上传并批改...' })

    try {
      const formData = new FormData()
      wordFiles.forEach(file => {
        formData.append('files', file)
      })
      formData.append('auto_grade', true)
      if (voteEnabled) {
        formData.append('vote_enabled', 'true')
        formData.append('vote_count', String(hasMultiModels ? 1 : voteCount))
        if (hasMultiModels) {
          formData.append('model_weights', JSON.stringify(modelWeights))
        }
      }

      setBatchProgress({ total: wordFiles.length, completed: 0, current: '正在上传并批改文件...' })
      
      const response = await api.post('/submissions/batch-upload', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 600000,
        onUploadProgress: (progressEvent) => {
          if (progressEvent.total) {
            const percent = Math.round((progressEvent.loaded * 100) / progressEvent.total)
            setBatchProgress(prev => ({ ...prev, current: `上传中 ${percent}%` }))
          }
        }
      })
      
      // 更新处理结果
      setBatchProgress(prev => ({
        ...prev,
        completed: response.data?.success_count || 0,
        current: '上传完成'
      }))

      message.success(`成功上传 ${response.data?.success_count || 0} 个文件`)
      if (response.data?.error_count > 0) {
        message.warning(`${response.data.error_count} 个文件上传失败`)
      }

      // 若有批改任务 ID，开始监控批改进度
      if (response.data?.batch_task_id) {
        completedMessageShownForTaskRef.current = null
        setTaskCompletedShown(false)

        setGradingProgress({
          total: response.data.success_count,
          completed: 0,
          failed: 0,
          current: '准备开始批改...',
          taskId: response.data.batch_task_id,
          isGrading: true
        })

        message.info('文件上传完成，开始自动批改...', 3)

        if (gradingIntervalRef.current) {
          clearInterval(gradingIntervalRef.current)
          gradingIntervalRef.current = null
        }
        gradingIntervalRef.current = setInterval(() => {
          pollGradingProgress(response.data.batch_task_id)
        }, 8000)
      } else {
        message.info('文件已上传，可以使用"批量批改"功能进行批改', 5)
      }

      // 显示批改结果并保存ID
      if (response.data?.results && response.data.results.length > 0) {
        const successResults = response.data.results.filter(r => r.success && r.batch_result_id)
        if (successResults.length > 0) {
          // 批改在后台进行，这里不立即显示结果
          message.info(`上传完成，已开始自动批改 ${successResults.length} 个文件，请等待批改完成`, 3)

          // 提示可以查看结果
          message.info('批改结果将在完成后自动更新到列表中', 5)
        }
      }

      setUploadModalVisible(false)
      setFileList([])
      form.resetFields()
      // 刷新批改结果列表（如果存在）
      loadBatchResults()
    } catch (error) {
      console.error('批量上传失败:', error)
      message.error('批量上传失败：' + getErrorMessage(error))
    } finally {
      setBatchUploading(false)
      setBatchProgress({ total: 0, completed: 0, current: '' })
      processingRef.current = false
    }
  }

  const handleBatchGrade = async () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请至少选择一个文档进行批改')
      return
    }

    // 只选择 batch_result 类型的记录
    const batchResultIds = batchResults
      .filter(r => selectedRowKeys.includes(r.id) && r.type === 'batch_result' && r.batch_result_id)
      .map(r => r.batch_result_id)

    if (batchResultIds.length === 0) {
      message.warning('请选择批量批改结果类型的文档')
      return
    }

    setBatchGrading(true)
    try {
      const payload = {
        result_ids: batchResultIds,
      }
      if (voteEnabled) {
        payload.vote_enabled = true
        payload.vote_count = hasMultiModels ? 1 : voteCount
        if (hasMultiModels) {
          payload.model_weights = JSON.stringify(modelWeights)
        }
      }
      const response = await api.post('/grading/batch-results/batch-grade', payload)
      message.success(`已开始批量批改 ${batchResultIds.length} 个文档`)

      // 如果有任务ID，开始监控批改进度
      if (response.data?.task_id) {
        completedMessageShownForTaskRef.current = null
        setTaskCompletedShown(false)

        setGradingProgress({
          total: batchResultIds.length,
          completed: 0,
          failed: 0,
          current: '准备开始批量批改...',
          taskId: response.data.task_id,
          isGrading: true
        })

        message.info('批量批改已开始，请等待完成...', 3)

        if (gradingIntervalRef.current) {
          clearInterval(gradingIntervalRef.current)
          gradingIntervalRef.current = null
        }
        gradingIntervalRef.current = setInterval(() => {
          pollGradingProgress(response.data.task_id)
        }, 8000) // 每 8 秒查询一次进度
      } else {
        // 如果没有任务ID，延迟刷新
        setTimeout(() => {
          loadBatchResults()
        }, 5000)
      }

      setSelectedRowKeys([])
    } catch (error) {
      console.error('批量批改失败:', error)
      message.error('批量批改失败：' + getErrorMessage(error))
    } finally {
      setBatchGrading(false)
    }
  }

  const handleBatchDelete = async () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请至少选择一个记录进行删除')
      return
    }

    // 准备要删除的记录列表
    const recordsToDelete = batchResults
      .filter(r => selectedRowKeys.includes(r.id))
      .map(r => ({
        id: r.type === 'teacher_document' ? r.document_id : r.batch_result_id,
        type: r.type
      }))

    if (recordsToDelete.length === 0) {
      message.warning('没有找到有效的记录进行删除')
      return
    }

    // 确认删除
    Modal.confirm({
      title: '确认批量删除',
      content: `确定要删除选中的 ${recordsToDelete.length} 个记录吗？此操作不可恢复。`,
      okText: '确定删除',
      cancelText: '取消',
      okType: 'danger',
      onOk: async () => {
        try {
          const response = await api.post('/grading/batch-delete', recordsToDelete)

          if (response.data.deleted_count > 0) {
            message.success(response.data.message)
          }

          if (response.data.error_count > 0) {
            message.warning(`${response.data.error_count} 个记录删除失败，请查看控制台了解详情`)
            console.error('批量删除错误:', response.data.errors)
          }

          stopGradingProgress()
          // 刷新列表
          setSelectedRowKeys([])
          loadBatchResults()
        } catch (error) {
          console.error('批量删除失败:', error)
          message.error('批量删除失败：' + getErrorMessage(error))
        }
      }
    })
  }


  const rowSelection = {
    selectedRowKeys,
    onChange: setSelectedRowKeys,
    getCheckboxProps: (record) => ({
      disabled: record.type !== 'batch_result' && record.type !== 'teacher_document', // 只允许选择batch_result和teacher_document类型
    }),
  }

  const columns = useMemo(() => [
    { title: '文件名', dataIndex: 'filename', key: 'filename' },
    { title: '学生姓名', dataIndex: 'student_name', key: 'student_name' },
    { title: '学号', dataIndex: 'student_id', key: 'student_id' },
    { title: '课程', dataIndex: 'course_name', key: 'course_name' },
    {
      title: '总分', dataIndex: 'total_score', key: 'total_score',
      render: (score) => {
        if (score === null || score === undefined || score === 0) {
          return <Tag color="orange">未批改</Tag>
        }
        return <strong style={{ color: 'var(--color-primary)' }}>{score}</strong>
      },
    },
    { title: '批改时间', dataIndex: 'created_at', key: 'created_at', render: (text) => formatApiDateTimeChina(text) },
    {
      title: '操作', key: 'action', width: 200,
      render: (_, record) => {
        const canDelete = (record.type === 'teacher_document' && record.document_id != null) || (record.type === 'batch_result' && record.batch_result_id != null)
        return (
          <Space size="small">
            <Button type="link" size="small" onClick={() => {
              if (record.type === 'teacher_document' && record.document_id) {
                navigate(`/teacher/grading/document/${record.document_id}`)
              } else if (record.type === 'batch_result' && record.batch_result_id) {
                navigate(`/teacher/grading/batch/${record.batch_result_id}`)
              } else { message.warning('无法确定文档类型') }
            }}>
              查看并批改
            </Button>
            {canDelete && (
              <Popconfirm title="确定要删除这个记录吗？" description="删除后将无法恢复，请谨慎操作。" onConfirm={() => handleDelete(record)} okText="确定" cancelText="取消">
                <Button type="link" danger size="small" icon={<DeleteOutlined />}>删除</Button>
              </Popconfirm>
            )}
          </Space>
        )
      },
    },
  ], [navigate, handleDelete])

  return (
    <div>
      <PageHeader
        title="批改中心"
        subtitle="批量上传综述报告，自动批改与人工复核"
        extra={
          <Space>
            <Button
              icon={<SettingOutlined />}
              onClick={handleOpenCalibrationModal}
            >
              评分校准
              {calibrationEnabled && <Tag color="green" style={{ marginLeft: 4 }}>已启用</Tag>}
            </Button>
            <Button
              type="primary"
              icon={<UploadOutlined />}
              onClick={() => setUploadModalVisible(true)}
            >
              批量上传报告
            </Button>
            <Button
              icon={<ThunderboltOutlined />}
              onClick={handleBatchGrade}
              disabled={selectedRowKeys.length === 0 || batchGrading}
              loading={batchGrading}
            >
              批量批改 ({selectedRowKeys.length})
            </Button>
            <Button
              danger
              icon={<DeleteOutlined />}
              onClick={handleBatchDelete}
              disabled={selectedRowKeys.length === 0}
            >
              批量删除 ({selectedRowKeys.length})
            </Button>
          </Space>
        }
      />

      {gradingProgress.isGrading && (
        <PollingProgressCard
          title="批改进度"
          percent={gradingProgress.total > 0 ? ((gradingProgress.completed + gradingProgress.failed) / gradingProgress.total) * 100 : 0}
          current={gradingProgress.completed + gradingProgress.failed}
          total={gradingProgress.total}
          failedCount={gradingProgress.failed}
          status={gradingProgress.completed + gradingProgress.failed >= gradingProgress.total ? 'completed' : 'active'}
        />
      )}

      <Table
        rowSelection={rowSelection}
        columns={columns}
        dataSource={batchResults}
        rowKey="id"
        pagination={{ pageSize: 10 }}
        loading={loading}
        locale={{
          emptyText: batchResults.length === 0 ? '暂无批量批改结果' : undefined
        }}
      />

      <Modal
        title="批量上传报告"
        open={uploadModalVisible}
        onCancel={() => {
          if (!batchUploading && !processingRef.current) {
            // 清除定时器
            if (uploadTimeoutRef.current) {
              clearTimeout(uploadTimeoutRef.current)
              uploadTimeoutRef.current = null
            }
            // 注意：不清除gradingIntervalRef，因为批改可能还在后台进行
            // gradingIntervalRef会在批改完成后自动清除
            setUploadModalVisible(false)
            setFileList([])
            // 只有在没有进行批改时才重置进度状态
            if (!gradingProgress.isGrading) {
              setGradingProgress({ total: 0, completed: 0, failed: 0, current: '', taskId: null, isGrading: false })
            }
            form.resetFields()
            processingRef.current = false
          }
        }}
        footer={null}
        width={600}
      >
        <Form form={form} layout="vertical">
          <Form.Item label="上传文件">
            <Alert
              message="提示"
              description="上传文件后会自动进行批改。支持单个文件或文件夹批量上传。"
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
            />

            <Upload
              directory={uploadMode === 'batch'}
              fileList={fileList}
              beforeUpload={() => false}
              onChange={(info) => {
                // 如果正在处理，忽略新的变化
                if (processingRef.current || batchUploading) {
                  return
                }

                if (uploadMode === 'batch' && info.fileList.length > 0) {
                  // 文件夹模式：延迟处理，等待所有文件都添加完成
                  // 清除之前的定时器
                  if (uploadTimeoutRef.current) {
                    clearTimeout(uploadTimeoutRef.current)
                  }
                  
                  // 设置新的定时器，延迟500ms处理（给文件列表足够时间更新）
                  uploadTimeoutRef.current = setTimeout(() => {
                    const files = info.fileList
                      .map(item => item.originFileObj)
                      .filter(Boolean)
                    
                    if (files.length > 0 && !processingRef.current && !batchUploading) {
                      setFileList([])
                      handleBatchUpload(files)
                    }
                    uploadTimeoutRef.current = null
                  }, 500)
                } else if (uploadMode === 'single' && info.fileList.length > 0) {
                  // 单个文件模式：选择文件后自动批改
                  const file = info.fileList[info.fileList.length - 1]?.originFileObj
                  if (file && !processingRef.current && !batchUploading) {
                    setFileList([])
                    handleBatchUpload([file])
                  }
                } else {
                  setFileList(info.fileList)
                }
              }}
              onDrop={(e) => {
                if (!batchUploading && !processingRef.current) {
                  handleBatchUpload(Array.from(e.dataTransfer.files))
                }
              }}
              showUploadList={uploadMode === 'single'}
              drag
            >
              <p className="ant-upload-drag-icon">
                <UploadOutlined />
              </p>
              <p className="ant-upload-text">
                {uploadMode === 'single' 
                  ? '点击或拖拽文件到此区域上传' 
                  : '点击或拖拽文件夹到此区域批量上传'}
              </p>
              <p className="ant-upload-hint">
                支持任意格式文件，单个文件不超过 10MB
              </p>
            </Upload>
            <div style={{ marginTop: 12 }}>
              <Space>
                <Button 
                  type={uploadMode === 'single' ? 'primary' : 'default'}
                  size="small"
                  onClick={() => setUploadMode('single')}
                  disabled={batchUploading}
                >
                  单个文件
                </Button>
                <Button 
                  type={uploadMode === 'batch' ? 'primary' : 'default'}
                  size="small"
                  onClick={() => setUploadMode('batch')}
                  disabled={batchUploading}
                >
                  文件夹上传
                </Button>
              </Space>
            </div>
          </Form.Item>

          <Form.Item>
            <Collapse
              ghost
              size="small"
              items={[{
                key: 'vote',
                label: <span><SettingOutlined style={{ marginRight: 6 }} />高级选项（批改投票）</span>,
                children: (
                  <Space direction="vertical" size="middle" style={{ width: '100%' }}>
                    <Space align="center">
                      <span>多轮投票批改</span>
                      <Switch checked={voteEnabled} onChange={setVoteEnabled} />
                      {voteEnabled && hasMultiModels && (
                        <Tag color="blue">多模型模式</Tag>
                      )}
                      {voteEnabled && !hasMultiModels && (
                        <Tag color="green">同模型模式</Tag>
                      )}
                    </Space>

                    {voteEnabled && (
                      <>
                        {!hasMultiModels && (
                          <Alert
                            type="info"
                            showIcon
                            message="仅检测到 1 个 LLM 配置，将使用同一模型重复调用模式"
                            description="如需使用不同模型分别打分，请先在「LLM 配置」页面配置多个模型。"
                          />
                        )}
                        <Space align="center">
                          <span>每个模型调用次数：</span>
                          <InputNumber
                            min={2} max={5} value={hasMultiModels ? 1 : voteCount}
                            onChange={v => setVoteCount(v || 3)}
                            disabled={hasMultiModels}
                            style={{ width: 70 }}
                          />
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            {hasMultiModels
                              ? '（多模型模式下每个模型各调用 1 次）'
                              : '（2~5 次，取平均值作为最终扣分）'}
                          </Typography.Text>
                        </Space>

                        {hasMultiModels && (
                          <Card size="small" title="模型权重" type="inner" style={{ marginTop: 8 }}>
                            <Typography.Text type="secondary" style={{ marginBottom: 8, display: 'block', fontSize: 12 }}>
                              权重用于加权平均计算最终分数；文字建议采用权重最高的模型的输出。
                              默认权重均为 1.0（系统自动归一化），范围为 0.1 ~ 3.0。
                            </Typography.Text>
                            <Space direction="vertical" style={{ width: '100%' }}>
                              {llmConfigs.map(cfg => (
                                <Space key={cfg.id} align="center" style={{ width: '100%', justifyContent: 'space-between' }}>
                                  <Typography.Text style={{ width: 200, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                    {cfg.config_name}（{cfg.model}）
                                    {cfg.is_active && <Tag color="green" style={{ marginLeft: 4 }}>当前</Tag>}
                                  </Typography.Text>
                                  <Space>
                                    <Select
                                      style={{ width: 130 }}
                                      value={modelWeights[cfg.id] != null ? modelWeights[cfg.id] : 1.0}
                                      onChange={v => setModelWeights(prev => ({ ...prev, [cfg.id]: v }))}
                                      options={WEIGHT_OPTIONS}
                                    />
                                    <InputNumber
                                      min={0.1} max={3.0} step={0.1}
                                      value={modelWeights[cfg.id] != null ? modelWeights[cfg.id] : 1.0}
                                      onChange={v => setModelWeights(prev => ({ ...prev, [cfg.id]: v != null ? v : 1.0 }))}
                                      style={{ width: 70 }}
                                      placeholder="自定义"
                                    />
                                  </Space>
                                </Space>
                              ))}
                            </Space>
                          </Card>
                        )}
                      </>
                    )}
                  </Space>
                ),
              }]}
            />
          </Form.Item>

          {batchUploading && (
            <Form.Item>
              <Card>
                <div style={{ marginBottom: 8 }}>
                  <span>上传进度：</span>
                  <span>{batchProgress.completed} / {batchProgress.total}</span>
                </div>
                {batchProgress.current && (
                  <div style={{ marginBottom: 8, color: 'var(--color-text-tertiary)', fontSize: '12px' }}>
                    {batchProgress.current}
                  </div>
                )}
                <Progress 
                  percent={batchProgress.total > 0 ? Math.round((batchProgress.completed / batchProgress.total) * 100) : 0}
                  status="active"
                />
              </Card>
            </Form.Item>
          )}
        </Form>
      </Modal>

      {/* AI评分校准设置弹窗 */}
      <Modal
        title="AI评分校准设置"
        open={calibrationModalVisible}
        onCancel={() => setCalibrationModalVisible(false)}
        footer={[
          <Button key="cancel" onClick={() => setCalibrationModalVisible(false)}>
            取消
          </Button>,
          <Button key="save" type="primary" loading={calibrationSaving} onClick={handleSaveCalibration}>
            保存
          </Button>,
        ]}
        width={720}
      >
        <Alert
          message="评分校准说明"
          description={
            <div>
              <p>用于抑制AI过高评分。当AI打分显著高于教师人工评分时，可通过以下方式调整：</p>
              <ul>
                <li><strong>分数缩放因子</strong>：&lt;1降低分数，=1保持原样，&gt;1提高分数</li>
                <li><strong>最小扣分率</strong>：确保每个章节至少扣除一定比例的分数</li>
              </ul>
            </div>
          }
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
        />

        <div style={{ display: 'flex', gap: 24 }}>
          <div style={{ flex: 7 }}>
            <Card title="校准参数" size="small">
              <div style={{ marginBottom: 16 }}>
                <Space>
                  <span>启用校准：</span>
                  <Switch
                    checked={calibrationEnabled}
                    onChange={setCalibrationEnabled}
                  />
                </Space>
              </div>

              <div style={{ marginBottom: 16 }}>
                <Space>
                  <span>
                    分数缩放因子：
                    <Tooltip title="<1降低分数，=1保持原样，>1提高分数">
                      <QuestionCircleOutlined style={{ marginLeft: 4 }} />
                    </Tooltip>
                  </span>
                  <InputNumber
                    min={0.5}
                    max={2.0}
                    step={0.05}
                    value={scalingFactor}
                    onChange={setScalingFactor}
                    disabled={!calibrationEnabled}
                    style={{ width: 120 }}
                  />
                </Space>
                <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)', marginTop: 4 }}>
                  {scalingFactor < 1
                    ? `效果：降低 ${((1 - scalingFactor) * 100).toFixed(0)}% 分数`
                    : scalingFactor > 1
                      ? `效果：提高 ${((scalingFactor - 1) * 100).toFixed(0)}% 分数`
                      : '效果：保持原始分数'}
                </div>
              </div>

              <div style={{ marginBottom: 16 }}>
                <Space>
                  <span>
                    最小扣分率：
                    <Tooltip title="确保每个章节至少扣除一定比例的分数">
                      <QuestionCircleOutlined style={{ marginLeft: 4 }} />
                    </Tooltip>
                  </span>
                  <InputNumber
                    min={0}
                    max={0.3}
                    step={0.01}
                    value={minDeductionRate}
                    onChange={setMinDeductionRate}
                    disabled={!calibrationEnabled}
                    style={{ width: 120 }}
                    formatter={value => `${(value * 100).toFixed(0)}%`}
                    parser={value => parseFloat(value) / 100 || 0}
                  />
                </Space>
                <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)', marginTop: 4 }}>
                  效果：每个章节至少扣 {(minDeductionRate * 100).toFixed(0)}% 分数
                </div>
              </div>

              <div style={{ marginBottom: 16 }}>
                <Space>
                  <span>最高分上限：</span>
                  <InputNumber
                    min={80}
                    max={100}
                    step={1}
                    value={maxScoreCap}
                    onChange={setMaxScoreCap}
                    disabled={!calibrationEnabled}
                    style={{ width: 120 }}
                  />
                </Space>
              </div>
            </Card>
          </div>

          <div style={{ flex: 5 }}>
            <Card title="校准效果预览" size="small">
              <Table
                dataSource={calibrationPreviewData}
                columns={[
                  {
                    title: '原始',
                    dataIndex: 'original',
                    key: 'original',
                    width: 55,
                  },
                  {
                    title: '校准后',
                    dataIndex: 'calibrated',
                    key: 'calibrated',
                    width: 60,
                  },
                  {
                    title: '变化',
                    dataIndex: 'changePercent',
                    key: 'changePercent',
                    width: 60,
                    render: (val) => (
                      <span style={{ color: parseFloat(val) < 0 ? 'var(--color-error)' : parseFloat(val) > 0 ? 'var(--color-success)' : 'var(--color-text-secondary)' }}>
                        {val}%
                      </span>
                    ),
                  },
                ]}
                size="small"
                pagination={false}
                scroll={{ y: 200 }}
              />
              <div style={{ fontSize: 12, color: 'var(--color-text-tertiary)', marginTop: 8 }}>
                * 预览基于当前配置参数计算
              </div>
            </Card>
          </div>
        </div>
      </Modal>

    </div>
  )
}

export default GradingCenter

