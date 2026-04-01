import React, { useState, useEffect, useRef, useMemo } from 'react'
import { Upload, Button, Card, Tabs, message, Progress, Table, Typography, Divider, Space, Tag, Collapse, Alert, Select, Popconfirm, Switch, Tooltip, Segmented } from 'antd'
import { UploadOutlined, FileTextOutlined, SearchOutlined, StarOutlined, DownloadOutlined, DatabaseOutlined, DeleteOutlined } from '@ant-design/icons'
import api, { getErrorMessage } from '../services/api'
import './QuickCheck.css'
const { Title, Paragraph, Text } = Typography
const { TabPane } = Tabs
const { Panel } = Collapse

const QuickCheck = () => {
  const [activeTab, setActiveTab] = useState('check')
  const [checkResult, setCheckResult] = useState(null)
  const [scoreResult, setScoreResult] = useState(null)
  const [loading, setLoading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState(0)
  const [uploadingFile, setUploadingFile] = useState(null)
  const [uploadMode, setUploadMode] = useState('single')
  const [batchUploadCount, setBatchUploadCount] = useState(0)
  const [currentBatchFile, setCurrentBatchFile] = useState(null)
  const [batchResults, setBatchResults] = useState(new Map())
  const [fileList, setFileList] = useState([])
  const [batchCompletedCount, setBatchCompletedCount] = useState(0)
  const [isBatchProcessing, setIsBatchProcessing] = useState(false) // 防止重复提交
  const [streamProgress, setStreamProgress] = useState(null) // 实时查重进度
  const [isCacheResult, setIsCacheResult] = useState(false) // 是否为缓存结果
  const [resultTimestamp, setResultTimestamp] = useState(null) // 结果时间戳
  const [maxDocs, setMaxDocs] = useState('') // 单文件查重对比文档数量，'' 表示全部
  const [historyDocs, setHistoryDocs] = useState([]) // 历史文档列表
  const [historyUploading, setHistoryUploading] = useState(false)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyUploadMode, setHistoryUploadMode] = useState('single') // single | batch
  const [duplicateThreshold, setDuplicateThreshold] = useState(0.98)
  const [useVector, setUseVector] = useState(true)
  const [useReranker, setUseReranker] = useState(true)
  const [useLLMJudge, setUseLLMJudge] = useState(true)
  /** 单文件查重：混合流水线 vs 纯大模型独立路径 */
  const [plagiarismCheckMode, setPlagiarismCheckMode] = useState('mixed')
  /** 纯大模型：异步任务 + 轮询（否则同步 POST similarity-llm-only） */
  const [llmOnlyAsync, setLlmOnlyAsync] = useState(true)
  const plagiarismTaskPollRef = useRef(null)

  // 目录上传时 antd Upload 的 onChange 会对每个文件触发一次：
  // 用防抖 + ref 锁确保一次选择文件夹只发起一次 /history-docs/batch 请求
  const historyBatchUploadTimerRef = useRef(null)
  const historyBatchUploadInFlightRef = useRef(false)
  // antd Upload(directory) 可能短时间多次触发 onChange，这里用 ref 硬锁避免重复发起批量互查
  const similarityBatchInFlightRef = useRef(false)

  // 状态持久化key
  const BATCH_STATE_KEY = 'quick_check_batch_state'
  const SINGLE_RESULT_KEY = 'quick_check_single_result'

  // 状态持久化函数
  const saveBatchState = (state, isCache = false) => {
    try {
      localStorage.setItem(BATCH_STATE_KEY, JSON.stringify({
        ...state,
        timestamp: Date.now(),
        version: '1.1',  // 版本号，用于后续兼容性检查
        activeTab,
        isCache: isCache  // 标记是否为缓存结果
      }))
    } catch (e) {
      console.warn('保存批量状态失败:', e)
    }
  }

  const loadBatchState = () => {
    try {
      const saved = localStorage.getItem(BATCH_STATE_KEY)
      if (saved) {
        const state = JSON.parse(saved)
        const age = Date.now() - state.timestamp

        // 缓存过期策略：30分钟自动过期
        if (age > 30 * 60 * 1000) {
          localStorage.removeItem(BATCH_STATE_KEY)
          return null
        }

        // 版本兼容性检查
        if (!state.version || state.version !== '1.1') {
          // 旧版本数据，清理后返回null
          localStorage.removeItem(BATCH_STATE_KEY)
          return null
        }

        // 只恢复最近5分钟内的非处理中状态，或标记为缓存结果
        const isRecent = age < 5 * 60 * 1000
        if (isRecent && !state.isBatchProcessing) {
          return { ...state, isCache: state.isCache || false }
        } else if (state.batchResults && Object.keys(state.batchResults).length > 0) {
          // 有结果的旧状态，标记为缓存结果
          return { ...state, isCache: true }
        } else {
          // 无用的旧状态，清理
          localStorage.removeItem(BATCH_STATE_KEY)
          return null
        }
      }
    } catch (e) {
      console.warn('加载批量状态失败:', e)
      // 出错时清理可能损坏的数据
      localStorage.removeItem(BATCH_STATE_KEY)
    }
    return null
  }

  const clearBatchState = () => {
    localStorage.removeItem(BATCH_STATE_KEY)
  }

  const saveSingleResult = (result) => {
    try {
      localStorage.setItem(SINGLE_RESULT_KEY, JSON.stringify({
        result,
        timestamp: Date.now(),
        activeTab
      }))
    } catch (e) {
      console.warn('保存单个结果失败:', e)
    }
  }

  const loadSingleResult = () => {
    try {
      const saved = localStorage.getItem(SINGLE_RESULT_KEY)
      if (saved) {
        const data = JSON.parse(saved)
        // 只恢复最近10分钟内的结果
        if (Date.now() - data.timestamp < 10 * 60 * 1000 && data.activeTab === activeTab) {
          return data.result
        } else {
          localStorage.removeItem(SINGLE_RESULT_KEY)
        }
      }
    } catch (e) {
      console.warn('加载单个结果失败:', e)
    }
    return null
  }

  const clearSingleResult = () => {
    localStorage.removeItem(SINGLE_RESULT_KEY)
  }

  useEffect(() => {
    if (activeTab === 'history') {
      loadHistoryDocs()
    }
  }, [activeTab])

  // 组件加载时恢复状态
  useEffect(() => {
    // 恢复批量处理状态
    const batchState = loadBatchState()
    if (batchState) {
      setBatchUploadCount(batchState.batchUploadCount || 0)
      setBatchCompletedCount(batchState.batchCompletedCount || 0)
      setCurrentBatchFile(batchState.currentBatchFile || null)
      setIsBatchProcessing(batchState.isBatchProcessing || false)

      // 恢复批量结果
      if (batchState.batchResults) {
        const resultsMap = new Map()
        Object.entries(batchState.batchResults).forEach(([key, value]) => {
          resultsMap.set(key, value)
        })
        setBatchResults(resultsMap)
      }

      // 设置缓存状态和时间戳
      setIsCacheResult(batchState.isCache || false)
      setResultTimestamp(batchState.timestamp || null)

      // 静默恢复状态，不显示消息提示
    }

    // 恢复单个文件结果
    const singleResult = loadSingleResult()
    if (singleResult) {
      if (activeTab === 'check') {
        setCheckResult(singleResult)
      } else {
        setScoreResult(singleResult)
      }
    }
  }, [activeTab])

  useEffect(() => {
    return () => {
      if (plagiarismTaskPollRef.current != null) {
        clearInterval(plagiarismTaskPollRef.current)
        plagiarismTaskPollRef.current = null
      }
    }
  }, [])

  const handleCheckSimilarity = async (file, silent = false, options = {}) => {
    // 检查文件类型
    const isWordFile = file.name.toLowerCase().endsWith('.doc') || file.name.toLowerCase().endsWith('.docx')
    if (!isWordFile) {
      if (!silent) message.error('只支持上传.doc和.docx格式的Word文档！')
      return null
    }

    const isLt100M = file.size / 1024 / 1024 < 100
    if (!isLt100M) {
      if (!silent) message.error('文档大小不能超过100MB！')
      return null
    }

    // 只在非批量模式下设置loading状态
    if (!silent) {
      // 清理之前的批量状态，确保单个文件查重结果不被批量结果干扰
      setBatchResults(new Map())
      setBatchUploadCount(0)
      setBatchCompletedCount(0)
      setCurrentBatchFile(null)
      clearBatchState() // 清理本地存储的批量状态

      setLoading(true)
      setUploadProgress(0)
      setUploadingFile(file.name)
      setStreamProgress({ progress: 0, message: '开始上传文件...', status: 'active' })
      message.info(
        plagiarismCheckMode === 'llm_only'
          ? (llmOnlyAsync
            ? `已提交纯大模型异步查重任务：${file.name}`
            : `开始纯大模型查重（较慢、按篇调用 LLM）：${file.name}`)
          : `开始上传文件：${file.name}`
      )
    }

    let eventSource = null
    let deferLoadingReset = false

    try {
      if (plagiarismTaskPollRef.current != null) {
        clearInterval(plagiarismTaskPollRef.current)
        plagiarismTaskPollRef.current = null
      }

      const useAsyncLlm =
        plagiarismCheckMode === 'llm_only' && llmOnlyAsync && !silent

      // 启动流式进度监听（纯大模型异步任务用轮询进度，不用 SSE）
      if (!silent && !useAsyncLlm) {
        eventSource = new EventSource(`${api.defaults.baseURL}/quick-check/similarity/stream`)

        eventSource.onmessage = (event) => {
          try {
            const data = JSON.parse(event.data)
            setStreamProgress({
              progress: data.progress,
              message: data.message,
              status: data.status === 'error' ? 'exception' : data.status === 'completed' ? 'success' : 'active'
            })
          } catch (e) {
            console.error('解析进度数据失败:', e)
          }
        }

        eventSource.onerror = () => {
          // 后端 SSE 在任务完成后会主动结束连接，浏览器可能触发 error 事件。
          // 为避免控制台刷屏和误导，这里不再打印错误或修改状态，只关闭连接。
          if (eventSource.readyState === EventSource.CLOSED) {
            return
          }
          try {
            eventSource.close()
          } catch (_) {
            // ignore
          }
        }
      }

      const formData = new FormData()
      formData.append('file', file)
      if (maxDocs !== '' && maxDocs != null) {
        formData.append('max_docs', String(maxDocs))
      }
      if (options.excludeDocId != null) {
        formData.append('exclude_doc_id', String(options.excludeDocId))
      }
      const similarityUrl =
        plagiarismCheckMode === 'llm_only'
          ? (useAsyncLlm ? '/quick-check/similarity-llm-only/async' : '/quick-check/similarity-llm-only')
          : '/quick-check/similarity'
      if (plagiarismCheckMode === 'mixed') {
        formData.append('use_vector', String(!!useVector))
        formData.append('use_reranker', String(!!useReranker))
        formData.append('use_llm_judge', String(!!useLLMJudge))
      }

      const config = {
        headers: {},
        timeout: useAsyncLlm ? 120000 : 900000, // 异步仅上传+建任务；同步最长 15 分钟
        onUploadProgress: (progressEvent) => {
          if (!silent && progressEvent.total) {
            const percentCompleted = Math.round((progressEvent.loaded * 100) / progressEvent.total)
            setUploadProgress(percentCompleted)
            // 更新流式进度显示上传状态
            setStreamProgress(prev => prev ? {
              ...prev,
              message: `上传中: ${percentCompleted}%`
            } : { progress: percentCompleted, message: `上传中: ${percentCompleted}%`, status: 'active' })
          }
        },
      }

      const response = await api.post(similarityUrl, formData, config)

      if (useAsyncLlm) {
        const taskId = response.data?.task_id
        if (!taskId) {
          throw new Error('未返回 task_id')
        }
        deferLoadingReset = true
        if (!silent) {
          setStreamProgress({
            progress: 0,
            message: response.data?.status === 'pending' ? '任务已提交，排队执行…' : '处理中…',
            status: 'active',
          })
        }

        const releaseCheckUi = () => {
          if (silent) return
          setLoading(false)
          setUploadProgress(0)
          setUploadingFile(null)
          setTimeout(() => {
            setStreamProgress(null)
          }, 2000)
        }

        const pollOnce = async () => {
          const { data } = await api.get(`/quick-check/task/${taskId}`, { timeout: 60000 })
          if (!silent) {
            setStreamProgress({
              progress: Math.min(100, Number(data.progress_percent) || 0),
              message: data.progress_message || '处理中…',
              status: 'active',
            })
          }
          if (data.status === 'completed') {
            if (plagiarismTaskPollRef.current != null) {
              clearInterval(plagiarismTaskPollRef.current)
              plagiarismTaskPollRef.current = null
            }
            if (!silent) {
              if (data.result) {
                setCheckResult(data.result)
                saveSingleResult(data.result)
                message.success('纯大模型查重完成（异步，结果为模型推断，仅供参考）')
              } else {
                message.warning('任务已完成但未返回结果')
              }
              setStreamProgress({ progress: 100, message: '查重完成！', status: 'success' })
              releaseCheckUi()
            }
            return 'done'
          }
          if (data.status === 'failed') {
            if (plagiarismTaskPollRef.current != null) {
              clearInterval(plagiarismTaskPollRef.current)
              plagiarismTaskPollRef.current = null
            }
            if (!silent) {
              message.error(data.error || '异步查重任务失败')
              setStreamProgress((prev) => prev ? { ...prev, status: 'exception', message: '任务失败' } : null)
              releaseCheckUi()
            }
            return 'failed'
          }
          return 'continue'
        }

        const r0 = await pollOnce()
        if (r0 === 'continue') {
          plagiarismTaskPollRef.current = setInterval(() => {
            void (async () => {
              try {
                await pollOnce()
              } catch (err) {
                if (plagiarismTaskPollRef.current != null) {
                  clearInterval(plagiarismTaskPollRef.current)
                  plagiarismTaskPollRef.current = null
                }
                if (!silent) {
                  message.error(`轮询失败：${getErrorMessage(err, '请稍后重试')}`)
                  setStreamProgress((prev) => prev ? { ...prev, status: 'exception', message: '轮询失败' } : null)
                  releaseCheckUi()
                }
              }
            })()
          }, 1500)
        }

        return response.data
      }

      if (!silent) {
        setCheckResult(response.data)
        const meta = response.data?.pipeline_meta
        if (meta?.mode === 'llm_only') {
          message.success('纯大模型查重完成（结果为模型推断，仅供参考）')
        } else {
          if (meta?.fallback && (useVector || useReranker || useLLMJudge)) {
            message.warning(`已回退到文本相似度（原因：${meta.fallback_reason || 'unknown'}）`)
          }
          message.success('查重完成！')
        }
        setStreamProgress({ progress: 100, message: '查重完成！', status: 'success' })
        saveSingleResult(response.data)
      }

      return response.data
    } catch (error) {
      console.error('查重失败:', error)
      if (plagiarismTaskPollRef.current != null) {
        clearInterval(plagiarismTaskPollRef.current)
        plagiarismTaskPollRef.current = null
      }
      if (!silent) {
        setStreamProgress(prev => prev ? { ...prev, status: 'exception', message: '查重失败' } : { progress: 0, message: '查重失败', status: 'exception' })
        message.error(`查重失败：${getErrorMessage(error, '请稍后重试')}`)
        setLoading(false)
        setUploadProgress(0)
        setUploadingFile(null)
      }
      return null
    } finally {
      if (!silent && !deferLoadingReset) {
        setLoading(false)
        setUploadProgress(0)
        setUploadingFile(null)
        setTimeout(() => {
          setStreamProgress(null)
        }, 2000)
      }
      if (eventSource) {
        eventSource.close()
      }
    }
  }

  const handleScoreDocument = async (file, silent = false) => {
    // 检查文件类型
    const isWordFile = file.name.toLowerCase().endsWith('.doc') || file.name.toLowerCase().endsWith('.docx')
    if (!isWordFile) {
      if (!silent) message.error('只支持上传.doc和.docx格式的Word文档！')
      return null
    }

    const isLt100M = file.size / 1024 / 1024 < 100
    if (!isLt100M) {
      if (!silent) message.error('文档大小不能超过100MB！')
      return null
    }
    
    // 只在非批量模式下设置loading状态
    if (!silent) {
      // 清理之前的批量状态，确保评分结果不被批量结果干扰
      setBatchResults(new Map())
      setBatchUploadCount(0)
      setBatchCompletedCount(0)
      setCurrentBatchFile(null)
      clearBatchState() // 清理本地存储的批量状态

      setLoading(true)
      setUploadProgress(0)
      setUploadingFile(file.name)
      message.info(`开始上传文件进行评分：${file.name}`)
    }
    
    try {
      const formData = new FormData()
      formData.append('file', file)
      
      const config = {
        headers: {},
        timeout: 300000, // 评分操作可能需要较长时间，设置为5分钟
        onUploadProgress: (progressEvent) => {
          if (!silent && progressEvent.total) {
            const percentCompleted = Math.round((progressEvent.loaded * 100) / progressEvent.total)
            setUploadProgress(percentCompleted)
          }
        },
      }
      
      const response = await api.post('/quick-check/score', formData, config)
      if (!silent) {
        setScoreResult(response.data.score_result)
        message.success('评分完成！')
        // 保存结果到本地存储
        saveSingleResult(response.data.score_result)
      }
      return response.data
    } catch (error) {
      console.error('评分失败:', error)
      if (!silent) {
        message.error(`评分失败：${getErrorMessage(error, '请稍后重试')}`)
      }
      return null
    } finally {
      if (!silent) {
        setLoading(false)
        setUploadProgress(0)
        setUploadingFile(null)
      }
    }
  }

  const loadHistoryDocs = async () => {
    setHistoryLoading(true)
    try {
      const res = await api.get('/history-docs')
      setHistoryDocs(res.data?.documents || [])
    } catch (e) {
      console.error('加载历史文档失败:', e)
      message.error('加载历史文档失败')
    } finally {
      setHistoryLoading(false)
    }
  }

  const handleDeleteHistoryDoc = async (docId) => {
    try {
      await api.delete(`/history-docs/${docId}`)
      message.success('已删除')
      loadHistoryDocs()
    } catch (e) {
      message.error(getErrorMessage(e, '删除失败'))
    }
  }

  const handleUploadToHistory = async (file) => {
    const isWord = file.name.toLowerCase().endsWith('.doc') || file.name.toLowerCase().endsWith('.docx')
    if (!isWord) {
      message.error('只支持.doc和.docx格式')
      return false
    }
    if (file.size / 1024 / 1024 >= 100) {
      message.error('文件大小不能超过100MB')
      return false
    }
    setHistoryUploading(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      formData.append('duplicate_threshold', String(duplicateThreshold))
      await api.post('/history-docs', formData, { headers: {}, timeout: 120000 })
      message.success('已上传到历史文档库')
      loadHistoryDocs()
      return false
    } catch (error) {
      message.error(getErrorMessage(error, '上传失败'))
      return false
    } finally {
      setHistoryUploading(false)
    }
  }

  const handleBatchUploadToHistory = async (files) => {
    if (historyBatchUploadInFlightRef.current) {
      return
    }
    historyBatchUploadInFlightRef.current = true
    const wordFiles = files.filter(f => {
      const isWord = f.name.toLowerCase().endsWith('.doc') || f.name.toLowerCase().endsWith('.docx')
      const isLt100M = f.size / 1024 / 1024 < 100
      return isWord && isLt100M
    })
    if (wordFiles.length === 0) {
      message.error('未找到符合条件的Word文档')
      return
    }
    setHistoryUploading(true)
    try {
      const formData = new FormData()
      wordFiles.forEach(f => formData.append('files', f))
      formData.append('duplicate_threshold', String(duplicateThreshold))
      const res = await api.post('/history-docs/batch', formData, {
        headers: {},
        timeout: 600000,
        maxContentLength: Infinity,
        maxBodyLength: Infinity,
      })
      const { success_count, failed_files } = res.data
      if (failed_files?.length > 0) {
        message.warning(`成功${success_count}个，失败${failed_files.length}个`)
      } else {
        message.success(`已上传${success_count}个文档到历史库`)
      }
      loadHistoryDocs()
    } catch (error) {
      message.error(getErrorMessage(error, '批量上传失败'))
    } finally {
      setHistoryUploading(false)
      historyBatchUploadInFlightRef.current = false
    }
  }

  const handleBatchUpload = async (files) => {
    // 防止重复提交
    if (isBatchProcessing || similarityBatchInFlightRef.current) {
      console.log('批量处理正在进行中，跳过此次请求')
      return
    }
    similarityBatchInFlightRef.current = true
    
    const wordFiles = files.filter(file => {
      const isWordFile = file.name.toLowerCase().endsWith('.doc') || file.name.toLowerCase().endsWith('.docx')
      const isLt100M = file.size / 1024 / 1024 < 100
      const isOfficeTemp = (file.name || '').startsWith('~$')
      return isWordFile && isLt100M && !isOfficeTemp
    })
    
    if (wordFiles.length === 0) {
      message.error('未找到符合条件的Word文档！')
      similarityBatchInFlightRef.current = false
      return
    }
    
    // 批量查重：使用批量API，让文件之间互相比较
    if (activeTab === 'check') {
      // 清理之前的单个文件状态，确保批量查重结果不被单个文件结果干扰
      setCheckResult(null)
      clearSingleResult()

      // 发起新请求时清除缓存标记
      setIsCacheResult(false)
      setResultTimestamp(null)

      setIsBatchProcessing(true)
      setBatchUploadCount(wordFiles.length)
      setBatchResults(new Map())
      setBatchCompletedCount(0)
      setCurrentBatchFile('正在批量查重...')

      // 保存初始状态
      saveBatchState({
        isBatchProcessing: true,
        batchUploadCount: wordFiles.length,
        batchCompletedCount: 0,
        currentBatchFile: '正在批量查重...',
        batchResults: {}
      }, false)

      try {
        const formData = new FormData()
        wordFiles.forEach(file => {
          formData.append('files', file)
        })
        // 批量互查不走“向量召回”，这里只控制重排/LLM 两层
        formData.append('use_reranker', String(!!useReranker))
        formData.append('use_llm_judge', String(!!useLLMJudge))
        
        console.log(`开始批量查重，文件数量: ${wordFiles.length}`)
        
        const response = await api.post('/quick-check/similarity-batch', formData, {
          headers: {
            'Content-Type': 'multipart/form-data',
          },
          timeout: 600000, // 批量查重可能需要更长时间，设置为10分钟
          maxContentLength: Infinity,
          maxBodyLength: Infinity,
          onUploadProgress: (progressEvent) => {
            if (progressEvent.total) {
              const percentCompleted = Math.round((progressEvent.loaded * 100) / progressEvent.total)
              console.log(`上传进度: ${percentCompleted}%`)
            }
          },
        })
        
        console.log('批量查重响应:', response.data)

        // 处理批量查重结果
        const responseData = response.data
        if (!responseData || typeof responseData !== 'object') {
          throw new Error('返回结果格式错误')
        }

        console.log('responseData结构:', {
          hasResults: !!responseData.results,
          resultsKeys: responseData.results ? Object.keys(responseData.results) : null,
          resultsType: typeof responseData.results,
          failedFiles: responseData.failed_files?.length || 0
        })

        // 检查是否有失败的文件
        if (responseData.failed_files && responseData.failed_files.length > 0) {
          const failedCount = responseData.failed_files.length
          const successfulCount = responseData.summary?.successful_files || 0
          message.warning(`${successfulCount}个文件处理成功，${failedCount}个文件处理失败`)

          // 显示失败文件详情
          console.warn('处理失败的文件:', responseData.failed_files)
          responseData.failed_files.forEach(failed => {
            console.warn(`文件: ${failed.filename}, 原因: ${failed.reason}`)
          })
        }

        const results = responseData.results || responseData
        console.log('results对象:', results)
        const newResults = new Map()
        Object.keys(results).forEach(filename => {
          console.log(`处理文件: ${filename}`, results[filename])
          newResults.set(filename, results[filename])
        })
        console.log('newResults Map大小:', newResults.size)
        
        setBatchResults(newResults)
        setBatchCompletedCount(wordFiles.length)
        setCurrentBatchFile('批量查重完成')
        setIsBatchProcessing(false)  // 确保处理状态为false
        setIsCacheResult(false)  // 标记为最新结果
        setResultTimestamp(Date.now())  // 设置结果时间戳

        console.log('批量查重完成 - 设置状态:', {
          batchResultsSize: newResults.size,
          batchCompletedCount: wordFiles.length,
          batchUploadCount: wordFiles.length,
          isBatchProcessing: false,
          isCacheResult: false,
          uploadMode: 'batch',
          activeTab: 'check'
        })

        // 确认状态设置生效
        setTimeout(() => {
          console.log('状态设置后确认:', {
            currentBatchResultsSize: batchResults.size,
            currentBatchCompletedCount: batchCompletedCount,
            currentBatchUploadCount: batchUploadCount,
            currentIsBatchProcessing: isBatchProcessing,
            currentUploadMode: uploadMode,
            currentActiveTab: activeTab
          })
        }, 100)

        // 保存完成状态
        const resultsObj = {}
        newResults.forEach((value, key) => {
          resultsObj[key] = value
        })
        saveBatchState({
          isBatchProcessing: false,
          batchUploadCount: wordFiles.length,
          batchCompletedCount: wordFiles.length,
          currentBatchFile: '批量查重完成',
          batchResults: resultsObj
        })

        // 延迟清理进度显示状态，让用户看到完成状态
        setTimeout(() => {
          console.log('清理进度状态')
          setBatchUploadCount(0)
          setBatchCompletedCount(0)
          setCurrentBatchFile(null)
        }, 2000)

      } catch (error) {
        console.error('批量查重失败:', error)
        setCurrentBatchFile(null)
        const errorMsg = getErrorMessage(error, '请稍后重试')
        console.error('错误详情:', errorMsg)
        message.error(`批量查重失败：${errorMsg}`)
        // 重置状态并清理本地存储
        setBatchUploadCount(0)
        setBatchResults(new Map())
        setBatchCompletedCount(0)
        setIsBatchProcessing(false)
        clearBatchState()
      } finally {
        // finally块中不再重复设置状态，因为已经在try/catch中处理了
        // 这里只确保isBatchProcessing为false
        setIsBatchProcessing(false)
        similarityBatchInFlightRef.current = false
      }
    } else {
      // 批量评分：仍然使用逐个处理的方式
      setBatchUploadCount(wordFiles.length)
      setBatchResults(new Map())
      setBatchCompletedCount(0)
      setIsBatchProcessing(true)

      // 保存初始状态
      saveBatchState({
        isBatchProcessing: true,
        batchUploadCount: wordFiles.length,
        batchCompletedCount: 0,
        currentBatchFile: '正在批量评分...',
        batchResults: {}
      })
      
      // 限制并发数量，避免同时发送太多请求导致超时
      const CONCURRENT_LIMIT = 2 // 同时最多处理2个文件
      let currentIndex = 0
      
      const processBatch = async () => {
        const promises = []
        
        // 创建并发任务
        for (let i = 0; i < CONCURRENT_LIMIT && currentIndex < wordFiles.length; i++) {
          const file = wordFiles[currentIndex]
          currentIndex++
          
          setCurrentBatchFile(file.name)
          
          const promise = (async () => {
            try {
              const result = await handleScoreDocument(file, true)
              
              if (result) {
                setBatchResults(prev => {
                  const newMap = new Map(prev)
                  newMap.set(file.name, result)
                  setBatchCompletedCount(newMap.size)
                  return newMap
                })
              } else {
                setBatchCompletedCount(prev => prev + 1)
              }
              return { success: true, filename: file.name }
            } catch (error) {
              console.error(`处理文件 ${file.name} 失败:`, error)
              setBatchCompletedCount(prev => prev + 1)
              return { success: false, filename: file.name, error }
            }
          })()
          
          promises.push(promise)
        }
        
        // 等待当前批次完成
        if (promises.length > 0) {
          await Promise.all(promises)
        }
        
        // 如果还有文件需要处理，继续处理下一批
        if (currentIndex < wordFiles.length) {
          await processBatch()
        } else {
          setCurrentBatchFile('所有文件处理完成')
          setIsBatchProcessing(false)

          // 保存完成状态
          const finalResults = {}
          batchResults.forEach((value, key) => {
            finalResults[key] = value
          })
          saveBatchState({
            isBatchProcessing: false,
            batchUploadCount: wordFiles.length,
            batchCompletedCount: wordFiles.length,
            currentBatchFile: '所有文件处理完成',
            batchResults: finalResults
          })

          // 延迟清理进度显示状态，让用户看到完成状态
          setTimeout(() => {
            setBatchUploadCount(0)
            setBatchCompletedCount(0)
            setCurrentBatchFile(null)
          }, 2000)
        }
      }
      
      await processBatch()
    }
  }

  const handleExportScore = async () => {
    if (!scoreResult) {
      message.warning('没有可导出的评分结果')
      return
    }
    
    try {
      const response = await api.post('/export/score-result', {
        filename: uploadingFile || '评分结果',
        score_result: scoreResult
      }, {
        responseType: 'blob'
      })
      
      const url = window.URL.createObjectURL(new Blob([response.data]))
      const link = document.createElement('a')
      link.href = url
      link.setAttribute('download', `${uploadingFile || '评分结果'}_评分结果.docx`)
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
      message.success('导出成功！')
    } catch (error) {
      console.error('导出失败:', error)
      message.error('导出失败：' + getErrorMessage(error))
    }
  }

  const similarityColumns = useMemo(() => {
    const verdictTag = (v) => {
      if (!v) return null
      const map = {
        plagiarism: { color: 'red', label: '抄袭' },
        paraphrase: { color: 'orange', label: '改写/意译' },
        coincidence: { color: 'default', label: '巧合/无关' },
      }
      const x = map[v] || { color: 'default', label: v }
      return <Tag color={x.color}>{x.label}</Tag>
    }
    const cols = [
      {
        title: '文档ID',
        dataIndex: 'doc_id',
        key: 'doc_id',
        width: 80,
      },
      {
        title: '文件名',
        dataIndex: 'filename',
        key: 'filename',
        ellipsis: true,
      },
    ]
    if (checkResult?.pipeline_meta?.mode === 'llm_only') {
      cols.push({
        title: '模型裁决',
        dataIndex: 'llm_verdict',
        key: 'llm_verdict',
        width: 110,
        render: (v) => verdictTag(v),
      })
    }
    cols.push(
      {
        title: '相似度',
        dataIndex: 'similarity',
        key: 'similarity',
        width: 220,
        render: (text, record) => (
          <Space direction="vertical" size={0}>
            <Space>
              <Progress
                percent={Number(text)}
                size="small"
                showInfo={false}
                status={text > 80 ? 'exception' : text > 30 ? 'active' : 'normal'}
                style={{ width: 100 }}
              />
              <Text strong>{text}%</Text>
            </Space>
            {record.lexical_similarity != null && record.reranker_max_similarity != null && (
              <Text type="secondary" style={{ fontSize: 11 }}>
                字面 {record.lexical_similarity}% · 重排 {record.reranker_max_similarity}%
              </Text>
            )}
          </Space>
        ),
      },
      {
        title: '相似片段数',
        dataIndex: 'similar_segments',
        key: 'similar_segments',
        width: 120,
        render: (segments) => segments?.length || 0,
      }
    )
    return cols
  }, [checkResult?.pipeline_meta?.mode])

  return (
    <div className="quick-check-container">
        <Tabs activeKey={activeTab} onChange={setActiveTab} className="quick-check-tabs">
          <TabPane tab={<><SearchOutlined /> 文档查重</>} key="check">
            <Card title="文档查重" bordered={false}>
              <Alert
                message="提示"
                description="上传Word文档，系统将与历史文档库进行比对查重。支持单个文件或批量文件夹上传。"
                type="info"
                showIcon
                style={{ marginBottom: 16 }}
                action={
                  (checkResult || batchResults.size > 0) && (
                    <Button
                      size="small"
                      onClick={() => {
                        setCheckResult(null)
                        setBatchResults(new Map())
                        setBatchUploadCount(0)
                        setBatchCompletedCount(0)
                        setCurrentBatchFile(null)
                        clearBatchState()
                        clearSingleResult()
                        message.success('已清除保存的结果')
                      }}
                    >
                      清除结果
                    </Button>
                  )
                }
              />
              
              <div style={{ marginBottom: 20 }}>
                <Space>
                  <Button 
                    type={uploadMode === 'single' ? 'primary' : 'default'}
                    onClick={() => setUploadMode('single')}
                  >
                    单个文件上传
                  </Button>
                  <Button 
                    type={uploadMode === 'batch' ? 'primary' : 'default'}
                    onClick={() => setUploadMode('batch')}
                  >
                    文件夹批量上传
                  </Button>
                  {uploadMode === 'single' && (
                    <>
                      <Tooltip title="混合：指纹+向量+重排+可选 LLM 终审。纯大模型：仅按篇调用 LLM，不跑向量/重排；受环境变量篇数与字数上限约束，更慢、更耗 token。">
                        <Segmented
                          size="small"
                          value={plagiarismCheckMode}
                          onChange={setPlagiarismCheckMode}
                          options={[
                            { value: 'mixed', label: '混合查重' },
                            { value: 'llm_only', label: '纯大模型' },
                          ]}
                        />
                      </Tooltip>
                      {plagiarismCheckMode === 'llm_only' && (
                        <Tooltip title="开启：提交后台任务并轮询进度（可关 SSE 假进度）。关闭：单次请求长连接等待直至算完。">
                          <span style={{ marginLeft: 8 }}>
                            异步任务 <Switch size="small" checked={llmOnlyAsync} onChange={setLlmOnlyAsync} />
                          </span>
                        </Tooltip>
                      )}
                      <span style={{ marginLeft: 8 }}>对比范围：</span>
                      <Select
                        value={maxDocs}
                        placeholder="全部历史文档"
                        style={{ width: 160 }}
                        onChange={(v) => setMaxDocs(v ?? '')}
                        options={[
                          { value: '', label: '全部' },
                          { value: 50, label: '最近50条' },
                          { value: 100, label: '最近100条' },
                          { value: 200, label: '最近200条' },
                          { value: 500, label: '最近500条' },
                          { value: 1000, label: '最近1000条' },
                        ]}
                      />
                      {plagiarismCheckMode === 'mixed' && (
                        <>
                          <span style={{ marginLeft: 12 }}>启用层：</span>
                          <Tooltip title="语义查重层 = 向量召回（Faiss/Embedding） + 重排精排（CrossEncoder）。关闭后将直接走文本相似度回退，速度快但效果弱。">
                            <span>
                              语义查重层 <Switch size="small" checked={useVector && useReranker} onChange={(v) => {
                                setUseVector(v)
                                setUseReranker(v)
                                if (!v) {
                                  setUseLLMJudge(false)
                                }
                              }} />
                            </span>
                          </Tooltip>
                          <Tooltip title="LLM语义终审。依赖语义查重层；使用系统中启用的模型配置（user_id=1）。">
                            <span style={{ marginLeft: 8 }}>
                              LLM语义终审 <Switch size="small" checked={useLLMJudge} disabled={!useVector || !useReranker} onChange={setUseLLMJudge} />
                            </span>
                          </Tooltip>
                        </>
                      )}
                    </>
                  )}
                </Space>
              </div>
              
              <Upload
                name="file"
                accept=".doc,.docx"
                fileList={fileList}
                beforeUpload={(file) => {
                  if (uploadMode === 'single') {
                    handleCheckSimilarity(file)
                    return false
                  }
                  return false
                }}
                onChange={(info) => {
                  // 处理文件夹上传（directory模式）
                  if (uploadMode === 'batch' && info.fileList.length > 0) {
                    // 防止重复处理：检查是否正在处理中
                    if (isBatchProcessing) {
                      console.log('批量处理正在进行中，跳过此次上传')
                      setFileList([])
                      return
                    }

                    const files = info.fileList
                      .map(item => item.originFileObj)
                      .filter(Boolean)

                    if (files.length > 0) {
                      // 直接调用批量处理，清空文件列表
                      setFileList([])
                      handleBatchUpload(files)
                    } else {
                      setFileList([])
                    }
                  } else {
                    setFileList([])
                  }
                }}
                onDrop={(e) => {
                  // 防止重复处理：检查是否正在处理中
                  if (uploadMode === 'batch' && !isBatchProcessing) {
                    const files = Array.from(e.dataTransfer.files)

                    if (files.length > 0) {
                      handleBatchUpload(files)
                    }
                  }
                }}
                directory={uploadMode === 'batch'}
                showUploadList={false}
                drag
              >
                <p className="ant-upload-drag-icon">
                  <UploadOutlined />
                </p>
                <p className="ant-upload-text">
                  {uploadMode === 'single' ? '点击或拖拽文件到此区域进行查重' : '点击或拖拽文件夹到此区域进行批量查重'}
                </p>
                <p className="ant-upload-hint">
                  只支持上传.doc和.docx格式的Word文档，单个文件大小不超过 100MB
                </p>
              </Upload>
              
              {uploadingFile && (
                <div style={{ marginTop: 20 }}>
                  <Text>正在上传: {uploadingFile}</Text>
                  <Progress percent={uploadProgress} status="active" />
                </div>
              )}

              {streamProgress && (
                <div style={{ marginTop: 10 }}>
                  <Text type="secondary">查重进度: {streamProgress.message}</Text>
                  <Progress
                    percent={streamProgress.progress}
                    status={streamProgress.status}
                    style={{ marginTop: 5 }}
                  />
                </div>
              )}

              {batchUploadCount > 0 && (
                <div style={{ marginTop: 20 }}>
                  <Space direction="vertical" style={{ width: '100%' }}>
                    <div>
                      <Text strong>批量处理进度</Text>
                    </div>
                    <div>
                      <Text type="secondary">总文件数：{batchUploadCount}</Text>
                      <br />
                      <Text type="secondary">已完成：{batchCompletedCount} / {batchUploadCount}</Text>
                      {currentBatchFile && (
                        <>
                          <br />
                          <Text type="secondary">当前处理：{currentBatchFile}</Text>
                        </>
                      )}
                    </div>
                    <Progress 
                      percent={batchUploadCount > 0 ? Math.round((batchCompletedCount / batchUploadCount) * 100) : 0} 
                      status={batchCompletedCount >= batchUploadCount ? "success" : "active"}
                      format={(percent) => `${percent}%`}
                    />
                  </Space>
                </div>
              )}

              {/* 单个文件查重结果 */}
              {checkResult && uploadMode === 'single' && (
                <div style={{ marginTop: 20 }}>
                  {checkResult.pipeline_meta?.mode === 'llm_only' && (
                    <Alert
                      message="纯大模型查重模式"
                      description="未使用向量/重排；相似度与说明来自大模型，仅供参考。具体对比篇数、正文截断长度与并发由服务端 PLAGIARISM_LLM_ONLY_* 配置。"
                      type="info"
                      showIcon
                      style={{ marginBottom: 12 }}
                    />
                  )}
                  {checkResult.pipeline_meta?.fallback && checkResult.pipeline_meta?.mode !== 'llm_only' && (
                    <Alert
                      message="本次查重已回退到文本相似度"
                      description={`原因：${checkResult.pipeline_meta?.fallback_reason || 'unknown'}。若你希望启用第3/4/5层，请检查指纹候选是否为空、向量索引是否可用，或打开对应开关。`}
                      type="warning"
                      showIcon
                      style={{ marginBottom: 12 }}
                    />
                  )}
                  <Card
                    title={
                      <Space>
                        查重结果
                        <Tag color="green">最新结果</Tag>
                        {checkResult.pipeline_meta?.mode === 'llm_only' && (
                          <Tag color="purple">纯大模型</Tag>
                        )}
                      </Space>
                    }
                    extra={
                      <Space>
                        <Tag color="blue">共检查 {checkResult.total_docs_checked} 个文档</Tag>
                        <Button
                          size="small"
                          type="link"
                          onClick={() => {
                            // 清空前端显示结果，不影响数据库
                            setCheckResult(null)
                            clearSingleResult()
                            message.success('已清空显示结果')
                          }}
                        >
                          清空结果
                        </Button>
                      </Space>
                    }
                  >
                    <Table
                      columns={similarityColumns}
                      dataSource={checkResult.results || []}
                      rowKey="doc_id"
                      pagination={{ pageSize: 10 }}
                      expandable={{
                        expandedRowRender: (record) => (
                          <div>
                            {record.llm_reasoning ? (
                              <>
                                <Title level={5}>模型说明</Title>
                                <Paragraph style={{ whiteSpace: 'pre-wrap' }}>{record.llm_reasoning}</Paragraph>
                                {record.llm_only_error && (
                                  <Paragraph type="danger">错误：{record.llm_only_error}</Paragraph>
                                )}
                                <Divider />
                              </>
                            ) : null}
                            <Title level={5}>相似片段：</Title>
                            {record.similar_segments && record.similar_segments.length > 0 ? (
                              <Collapse>
                                {record.similar_segments.map((seg, idx) => (
                                  <Panel header={`片段 ${idx + 1} (相似度: ${seg.similarity}%)`} key={idx}>
                                    <Paragraph>
                                      <Text strong>原文片段：</Text>
                                      <br />
                                      {seg.text1_segment}
                                    </Paragraph>
                                    <Divider />
                                    <Paragraph>
                                      <Text strong>对比文档片段：</Text>
                                      <br />
                                      {seg.text2_segment}
                                    </Paragraph>
                                  </Panel>
                                ))}
                              </Collapse>
                            ) : (
                              <Text type="secondary">未找到相似片段</Text>
                            )}
                          </div>
                        ),
                      }}
                    />
                  </Card>
                </div>
              )}

              {/* 缓存结果提示 */}
              {isCacheResult && batchResults.size > 0 && (
                <Alert
                  message="显示的是缓存结果"
                  description="这可能是之前查重的结果。如果需要获取最新结果，请重新上传文件进行查重。"
                  type="warning"
                  showIcon
                  style={{ marginBottom: 16 }}
                />
              )}

              {/* 批量查重结果 */}
              {(() => {
                // 检查是否应该显示批量结果
                const isCheckTab = activeTab === 'check'
                const hasResults = batchResults.size > 0
                const isCompleted = batchCompletedCount >= batchUploadCount || (!isBatchProcessing && batchResults.size > 0)

                const shouldShow = isCheckTab && hasResults && isCompleted

                console.log('批量结果显示条件:', {
                  activeTab,
                  isCheckTab,
                  uploadMode,
                  batchResultsSize: batchResults.size,
                  batchCompletedCount,
                  batchUploadCount,
                  isBatchProcessing,
                  isCompleted,
                  shouldShow,
                  batchResultsKeys: Array.from(batchResults.keys())
                })

                // 如果有批量结果但条件不满足，强制显示用于调试
                if (isCheckTab && hasResults && !shouldShow) {
                  console.warn('批量结果存在但条件不满足，强制显示:', {
                    batchCompletedCount,
                    batchUploadCount,
                    isBatchProcessing
                  })
                  return true
                }

                return shouldShow
              })() && (
                <div style={{ marginTop: 20 }}>
                  <Card
                    title={
                      <Space>
                        批量查重结果
                        <Tag color={isCacheResult ? "orange" : "green"}>
                          {isCacheResult ? "缓存结果" : "最新结果"}
                        </Tag>
                      </Space>
                    }
                    extra={
                      <Space>
                        <Tag color="blue">共处理 {batchResults.size} 个文件</Tag>
                        {resultTimestamp && (
                          <Text type="secondary" style={{ fontSize: '12px' }}>
                            {new Date(resultTimestamp).toLocaleString()}
                          </Text>
                        )}
                        {isCacheResult && (
                          <Button
                            size="small"
                            type="primary"
                            onClick={() => {
                              // 重新发起查重请求
                              setIsCacheResult(false)
                              setResultTimestamp(null)
                              // 这里可以触发重新查重逻辑
                              message.info('请重新上传文件进行查重')
                            }}
                          >
                            重新查重
                          </Button>
                        )}
                        <Button
                          size="small"
                          type="link"
                          onClick={() => {
                            // 清空前端显示结果，不影响数据库
                            setBatchResults(new Map())
                            setBatchUploadCount(0)
                            setBatchCompletedCount(0)
                            setCurrentBatchFile(null)
                            setIsCacheResult(false)
                            setResultTimestamp(null)
                            clearBatchState()
                            message.success('已清空显示结果')
                          }}
                        >
                          清空结果
                        </Button>
                      </Space>
                    }
                  >
                    <Collapse>
                      {Array.from(batchResults.entries()).map(([filename, result]) => {
                        const maxSimilarity = result.results && result.results.length > 0 
                          ? Math.max(...result.results.map(r => r.similarity))
                          : 0
                        const hasHighSimilarity = maxSimilarity >= 30
                        
                        return (
                          <Panel 
                            header={
                              <Space>
                                <FileTextOutlined />
                                <Text strong>{filename}</Text>
                                <Tag color={hasHighSimilarity ? 'red' : 'green'}>
                                  最高相似度: {maxSimilarity.toFixed(2)}%
                                </Tag>
                                <Text type="secondary">({result.total_docs_checked || 0} 个对比文档)</Text>
                              </Space>
                            } 
                            key={filename}
                          >
                            {result.results && result.results.length > 0 ? (
                              <Table
                                columns={similarityColumns}
                                dataSource={result.results}
                                rowKey="doc_id"
                                pagination={{ pageSize: 5 }}
                                size="small"
                                expandable={{
                                  expandedRowRender: (record) => (
                                    <div>
                                      <Title level={5}>相似片段：</Title>
                                      {record.similar_segments && record.similar_segments.length > 0 ? (
                                        <Collapse>
                                          {record.similar_segments.map((seg, idx) => (
                                            <Panel header={`片段 ${idx + 1} (相似度: ${seg.similarity}%)`} key={idx}>
                                              <Paragraph>
                                                <Text strong>原文片段：</Text>
                                                <br />
                                                {seg.text1_segment}
                                              </Paragraph>
                                              <Divider />
                                              <Paragraph>
                                                <Text strong>对比文档片段：</Text>
                                                <br />
                                                {seg.text2_segment}
                                              </Paragraph>
                                            </Panel>
                                          ))}
                                        </Collapse>
                                      ) : (
                                        <Text type="secondary">未找到相似片段</Text>
                                      )}
                                    </div>
                                  ),
                                }}
                              />
                            ) : (
                              <Text type="secondary">未找到相似文档</Text>
                            )}
                          </Panel>
                        )
                      })}
                    </Collapse>
                  </Card>
                </div>
              )}
            </Card>
          </TabPane>

          <TabPane tab={<><DatabaseOutlined /> 历史文档库</>} key="history">
            <Card title="历史文档库" bordered={false}>
              <Alert
                message="提示"
                description="上传文档到历史库后，单文件查重将与此库进行比对。支持单个文件或文件夹批量上传，相似度超过阈值将拒绝上传。"
                type="info"
                showIcon
                style={{ marginBottom: 16 }}
              />
              <Space direction="vertical" style={{ width: '100%' }} size="middle">
                <Space wrap>
                  <span>重复判定阈值：</span>
                  <Select
                    value={duplicateThreshold}
                    style={{ width: 120 }}
                    onChange={setDuplicateThreshold}
                    options={[
                      { value: 0.90, label: '90%' },
                      { value: 0.95, label: '95%' },
                      { value: 0.98, label: '98%' },
                      { value: 0.99, label: '99%' },
                    ]}
                  />
                  <span style={{ color: '#888' }}>相似度超过此值视为重复，拒绝上传</span>
                </Space>
                <Space>
                  <Button
                    type={historyUploadMode === 'single' ? 'primary' : 'default'}
                    onClick={() => setHistoryUploadMode('single')}
                  >
                    单个文件上传
                  </Button>
                  <Button
                    type={historyUploadMode === 'batch' ? 'primary' : 'default'}
                    onClick={() => setHistoryUploadMode('batch')}
                  >
                    文件夹批量上传
                  </Button>
                </Space>
                <Upload
                  accept=".doc,.docx"
                  showUploadList={false}
                  directory={historyUploadMode === 'batch'}
                  beforeUpload={(file) => {
                    if (historyUploadMode === 'single') {
                      handleUploadToHistory(file)
                    }
                    return false
                  }}
                  onChange={(info) => {
                    if (historyUploadMode !== 'batch') return
                    const files = info.fileList.map(i => i.originFileObj).filter(Boolean)
                    if (files.length === 0) return

                    // 防抖：等待文件列表稳定后再触发一次批量上传
                    if (historyBatchUploadTimerRef.current) {
                      clearTimeout(historyBatchUploadTimerRef.current)
                    }
                    historyBatchUploadTimerRef.current = setTimeout(() => {
                      const uniq = []
                      const seen = new Set()
                      for (const f of files) {
                        const key = `${f.name}@@${f.size}`
                        if (seen.has(key)) continue
                        seen.add(key)
                        uniq.push(f)
                      }
                      handleBatchUploadToHistory(uniq)
                    }, 300)
                  }}
                  disabled={historyUploading}
                >
                  <Button icon={<UploadOutlined />} loading={historyUploading}>
                    {historyUploadMode === 'single' ? '上传文档到历史库' : '拖拽文件夹到此处批量上传'}
                  </Button>
                </Upload>
                <Table
                  loading={historyLoading}
                  dataSource={historyDocs}
                  rowKey="id"
                  columns={[
                    { title: 'ID', dataIndex: 'id', width: 80 },
                    { title: '文件名', dataIndex: 'filename', ellipsis: true },
                    {
                      title: '大小',
                      dataIndex: 'file_size',
                      width: 100,
                      render: (v) => {
                      if (!v) return '-'
                      if (v >= 1024 * 1024) return `${(v / 1024 / 1024).toFixed(1)} MB`
                      return `${(v / 1024).toFixed(1)} KB`
                    },
                    },
                    {
                      title: '上传时间',
                      dataIndex: 'created_at',
                      width: 180,
                      render: (v) => v ? new Date(v).toLocaleString() : '-',
                    },
                    {
                      title: '操作',
                      width: 100,
                      render: (_, record) => (
                        <Popconfirm
                          title="确定删除此文档？"
                          onConfirm={() => handleDeleteHistoryDoc(record.id)}
                        >
                          <Button type="link" danger size="small" icon={<DeleteOutlined />}>
                            删除
                          </Button>
                        </Popconfirm>
                      ),
                    },
                  ]}
                  pagination={{ pageSize: 10 }}
                />
              </Space>
            </Card>
          </TabPane>
          
          <TabPane tab={<><StarOutlined /> 文档评分</>} key="score">
            <Card title="文档评分" bordered={false}>
              <Alert
                message="提示"
                description="上传Word文档，系统将使用AI进行自动评分。支持单个文件或批量文件夹上传。"
                type="info"
                showIcon
                style={{ marginBottom: 16 }}
              />
              
              <div style={{ marginBottom: 20 }}>
                <Space>
                  <Button 
                    type={uploadMode === 'single' ? 'primary' : 'default'}
                    onClick={() => setUploadMode('single')}
                  >
                    单个文件上传
                  </Button>
                  <Button 
                    type={uploadMode === 'batch' ? 'primary' : 'default'}
                    onClick={() => setUploadMode('batch')}
                  >
                    文件夹批量上传
                  </Button>
                </Space>
              </div>
              
              <Upload
                name="file"
                accept=".doc,.docx"
                fileList={fileList}
                beforeUpload={(file) => {
                  if (uploadMode === 'single') {
                    handleScoreDocument(file)
                    return false
                  }
                  return false
                }}
                onChange={(info) => {
                  // 处理文件夹上传（directory模式）
                  if (uploadMode === 'batch' && info.fileList.length > 0) {
                    // 防止重复处理：检查是否正在处理中
                    if (isBatchProcessing) {
                      console.log('批量处理正在进行中，跳过此次上传')
                      setFileList([])
                      return
                    }

                    const files = info.fileList
                      .map(item => item.originFileObj)
                      .filter(Boolean)

                    if (files.length > 0) {
                      // 直接调用批量处理，清空文件列表
                      setFileList([])
                      handleBatchUpload(files)
                    } else {
                      setFileList([])
                    }
                  } else {
                    setFileList([])
                  }
                }}
                onDrop={(e) => {
                  // 防止重复处理：检查是否正在处理中
                  if (uploadMode === 'batch' && !isBatchProcessing) {
                    const files = Array.from(e.dataTransfer.files)

                    if (files.length > 0) {
                      handleBatchUpload(files)
                    }
                  }
                }}
                directory={uploadMode === 'batch'}
                showUploadList={false}
                drag
              >
                <p className="ant-upload-drag-icon">
                  <UploadOutlined />
                </p>
                <p className="ant-upload-text">
                  {uploadMode === 'single' ? '点击或拖拽文件到此区域进行评分' : '点击或拖拽文件夹到此区域进行批量评分'}
                </p>
                <p className="ant-upload-hint">
                  只支持上传.doc和.docx格式的Word文档，单个文件大小不超过 100MB
                </p>
              </Upload>
              
              {uploadingFile && (
                <div style={{ marginTop: 20 }}>
                  <Text>正在上传: {uploadingFile}</Text>
                  <Progress percent={uploadProgress} status="active" />
                </div>
              )}
              
              {scoreResult && uploadMode === 'single' && (
                <div style={{ marginTop: 20 }}>
                  <Card
                    title="评分结果"
                    extra={
                      <Space>
                        <Button
                          type="primary"
                          icon={<DownloadOutlined />}
                          onClick={handleExportScore}
                        >
                          导出Word文档
                        </Button>
                        <Button
                          size="small"
                          onClick={() => {
                            // 清空前端显示结果，不影响数据库
                            setScoreResult(null)
                            clearSingleResult()
                            message.success('已清空显示结果')
                          }}
                        >
                          清空结果
                        </Button>
                      </Space>
                    }
                  >
                    <Space direction="vertical" style={{ width: '100%' }}>
                      <div>
                        <Text strong>总得分：</Text>
                        <Title level={2} style={{ display: 'inline', marginLeft: 8 }}>
                          {scoreResult.score} 分
                        </Title>
                      </div>
                      <Divider />
                      <div>
                        <Title level={4}>评分理由：</Title>
                        <Paragraph style={{ whiteSpace: 'pre-wrap' }}>
                          {scoreResult.detailed_reasoning}
                        </Paragraph>
                      </div>
                    </Space>
                  </Card>
                </div>
              )}
            </Card>
          </TabPane>
        </Tabs>
    </div>
  )
}

export default QuickCheck

