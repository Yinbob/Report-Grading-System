import React, { useState, useEffect, useRef, useMemo, useCallback } from 'react'
import { Upload, Button, Card, Tabs, message, Progress, Table, Typography, Divider, Space, Tag, Collapse, Alert, Select, Popconfirm, Switch, Tooltip, Segmented } from 'antd'
import { UploadOutlined, FileTextOutlined, SearchOutlined, DatabaseOutlined, DeleteOutlined, SettingOutlined } from '@ant-design/icons'
import api, { getErrorMessage } from '../services/api'
import { formatApiDateTimeChina } from '../utils/formatApiDateTime'
import PageHeader from '../components/PageHeader'
import PollingProgressCard from '../components/PollingProgressCard'
import EmptyState from '../components/EmptyState'
import './QuickCheck.css'
const { Title, Paragraph, Text } = Typography
const { Panel } = Collapse

const QuickCheck = () => {
  const [activeTab, setActiveTab] = useState('check')
  const [checkResult, setCheckResult] = useState(null)
  const [loading, setLoading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState(0)
  const [uploadingFile, setUploadingFile] = useState(null)
  const [uploadMode, setUploadMode] = useState('single')
  const [batchUploadCount, setBatchUploadCount] = useState(0)
  const [currentBatchFile, setCurrentBatchFile] = useState(null)
  const [batchResults, setBatchResults] = useState(new Map())
  const [fileList, setFileList] = useState([])
  const [batchCompletedCount, setBatchCompletedCount] = useState(0)
  /** 批量异步任务：与后端 progress_percent 一致（非「已完成文件数」） */
  const [batchRunPercent, setBatchRunPercent] = useState(0)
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
  const [useLLMJudge, setUseLLMJudge] = useState(false)
  /** 单文件查重：混合流水线 vs 纯大模型独立路径 */
  const [plagiarismCheckMode, setPlagiarismCheckMode] = useState('mixed')
  /** 文件夹批量：mutual=本批两两互查；vs_history=每篇与历史库比对 */
  const [batchCompareMode, setBatchCompareMode] = useState('mutual')
  const plagiarismTaskPollRef = useRef(null)
  /** 每次开启新一轮 task 轮询时递增，用于丢弃上一轮的异步回调，避免重复 toast / 进度 */
  const plagiarismPollSessionRef = useRef(0)

  // 目录上传时 antd Upload 的 onChange 会对每个文件触发一次：
  // 用防抖 + ref 锁确保一次选择文件夹只发起一次 /history-docs/batch 请求
  const historyBatchUploadTimerRef = useRef(null)
  const historyBatchUploadInFlightRef = useRef(false)
  // antd Upload(directory) 可能短时间多次触发 onChange，这里用 ref 硬锁避免重复发起批量互查
  const similarityBatchInFlightRef = useRef(false)

  // 状态持久化key
  const BATCH_STATE_KEY = 'quick_check_batch_state'
  const SINGLE_RESULT_KEY = 'quick_check_single_result'
  const PENDING_TASK_KEY = 'quick_check_pending_task'
  const PENDING_TASK_MAX_AGE_MS = 2 * 60 * 60 * 1000

  const clearPendingPlagiarismTask = () => {
    try {
      localStorage.removeItem(PENDING_TASK_KEY)
    } catch (e) {
      console.warn(e)
    }
  }

  const savePendingPlagiarismTask = (payload) => {
    try {
      localStorage.setItem(
        PENDING_TASK_KEY,
        JSON.stringify({ ...payload, savedAt: Date.now() }),
      )
    } catch (e) {
      console.warn('保存进行中的查重任务失败:', e)
    }
  }

  const loadPendingPlagiarismTask = () => {
    try {
      const raw = localStorage.getItem(PENDING_TASK_KEY)
      if (!raw) return null
      const p = JSON.parse(raw)
      if (!p.taskId) {
        clearPendingPlagiarismTask()
        return null
      }
      if (Date.now() - (p.savedAt || 0) > PENDING_TASK_MAX_AGE_MS) {
        clearPendingPlagiarismTask()
        return null
      }
      return p
    } catch (e) {
      console.warn(e)
      clearPendingPlagiarismTask()
      return null
    }
  }

  const beginPlagiarismTaskPolling = useCallback((taskId, { silent = false, fileLabel = '', checkMode = 'mixed', kind = 'single', batchFileCount = 0 } = {}) => {
    if (plagiarismTaskPollRef.current != null) {
      clearInterval(plagiarismTaskPollRef.current)
      plagiarismTaskPollRef.current = null
    }

    const session = ++plagiarismPollSessionRef.current
    const guard = { terminal: false, inFlight: false }

    const releaseCheckUi = () => {
      if (silent) return
      setLoading(false)
      setUploadProgress(0)
      setUploadingFile(null)
      setStreamProgress(null)
      if (kind === 'batch') {
        setCurrentBatchFile(null)
        setIsBatchProcessing(false)
        setBatchRunPercent(0)
      }
    }

    const stopInterval = () => {
      if (plagiarismTaskPollRef.current != null) {
        clearInterval(plagiarismTaskPollRef.current)
        plagiarismTaskPollRef.current = null
      }
    }

    const pollOnce = async () => {
      if (session !== plagiarismPollSessionRef.current) return 'done'
      if (guard.terminal) return 'done'
      if (guard.inFlight) return 'continue'
      guard.inFlight = true
      let data
      try {
        try {
          const res = await api.get(`/quick-check/task/${taskId}`, { timeout: 60000 })
          data = res.data
          if (session !== plagiarismPollSessionRef.current) return 'done'
        } catch (err) {
          if (err.response?.status === 404) {
            if (session !== plagiarismPollSessionRef.current) return 'done'
            guard.terminal = true
            stopInterval()
            clearPendingPlagiarismTask()
            if (!silent) {
              message.warning('查重任务已过期或不存在（可能已在服务端清理），请重新上传')
              similarityBatchInFlightRef.current = false
              setLoading(false)
              setUploadProgress(0)
              setUploadingFile(null)
              setStreamProgress(null)
              if (kind === 'batch') {
                setIsBatchProcessing(false)
                setCurrentBatchFile(null)
                setBatchUploadCount(0)
                setBatchCompletedCount(0)
                setBatchRunPercent(0)
              }
            }
            return 'failed'
          }
          throw err
        }

        const st = typeof data.status === 'string' ? data.status.toLowerCase() : data.status
        if (st === 'completed') {
          if (session !== plagiarismPollSessionRef.current) return 'done'
          if (guard.terminal) return 'done'
          guard.terminal = true
          stopInterval()
          clearPendingPlagiarismTask()
          if (!silent) {
            const r = data.result
            const _looksLikeBatchFileEntry = (v) =>
              v &&
              typeof v === 'object' &&
              typeof v.original_file === 'string' &&
              Array.isArray(v.results)
            const isBatchResult =
              r &&
              r.results &&
              typeof r.results === 'object' &&
              !Array.isArray(r.results) &&
              Object.keys(r.results).length > 0 &&
              _looksLikeBatchFileEntry(r.results[Object.keys(r.results)[0]])

            if (isBatchResult) {
              const resultsObj = r.results
              const newResults = new Map()
              Object.keys(resultsObj).forEach((k) => newResults.set(k, resultsObj[k]))
              setBatchResults(newResults)
              const n = batchFileCount || Object.keys(resultsObj).length
              setBatchUploadCount(n)
              setBatchCompletedCount(Object.keys(resultsObj).length)
              setCurrentBatchFile(null)
              setIsBatchProcessing(false)
              setIsCacheResult(false)
              setResultTimestamp(Date.now())
              const plain = {}
              newResults.forEach((v, k) => {
                plain[k] = v
              })
              saveBatchState(
                {
                  isBatchProcessing: false,
                  batchUploadCount: n,
                  batchCompletedCount: Object.keys(resultsObj).length,
                  currentBatchFile: '批量查重完成',
                  batchResults: plain,
                },
                false,
              )
              if (r.failed_files?.length > 0) {
                message.warning(
                  `批量查重完成：${r.summary?.successful_files ?? Object.keys(resultsObj).length} 个成功，${r.failed_files.length} 个失败`,
                )
              } else {
                message.success('批量查重完成')
              }
            } else if (r) {
              setCheckResult(r)
              try {
                localStorage.setItem(
                  SINGLE_RESULT_KEY,
                  JSON.stringify({
                    result: r,
                    timestamp: Date.now(),
                    activeTab: 'check',
                  }),
                )
              } catch (e) {
                console.warn(e)
              }
              if (checkMode === 'llm_only') {
                message.success('纯大模型查重完成（异步，结果为模型推断，仅供参考）')
              } else {
                message.success('查重完成！')
              }
            } else {
              message.warning('任务已完成但未返回结果')
            }
            releaseCheckUi()
          }
          return 'done'
        }
        if (st === 'failed') {
          if (session !== plagiarismPollSessionRef.current) return 'done'
          if (guard.terminal) return 'done'
          guard.terminal = true
          stopInterval()
          clearPendingPlagiarismTask()
          if (!silent) {
            message.error(data.error || '异步查重任务失败')
            if (kind === 'batch') {
              setIsBatchProcessing(false)
              setBatchUploadCount(0)
              setBatchCompletedCount(0)
              setBatchRunPercent(0)
              setCurrentBatchFile(null)
            }
            releaseCheckUi()
          }
          return 'failed'
        }

        if (!silent) {
          const pct = Math.min(100, Number(data.progress_percent) || 0)
          if (kind === 'batch' && batchFileCount > 0) {
            setBatchUploadCount(batchFileCount)
            setBatchRunPercent(pct)
            setCurrentBatchFile(data.progress_message || '批量查重…')
          } else {
            setStreamProgress({
              progress: pct,
              message: data.progress_message || '处理中…',
              status: 'active',
            })
          }
        }
        return 'continue'
      } finally {
        guard.inFlight = false
      }
    }

    return (async () => {
      try {
        const r0 = await pollOnce()
        if (r0 === 'continue') {
          plagiarismTaskPollRef.current = setInterval(() => {
            void (async () => {
              try {
                await pollOnce()
              } catch (err) {
                if (!silent) {
                  message.warning(
                    `暂时拉取查重进度失败，几秒后会自动重试：${getErrorMessage(err, '网络异常')}`,
                  )
                  setStreamProgress((prev) =>
                    prev
                      ? { ...prev, status: 'active', message: `${prev.message || '处理中'}（进度拉取中断，重试中…）` }
                      : null,
                  )
                }
              }
            })()
          }, 3500)
        }
      } catch (err) {
        if (!silent) {
          message.warning(
            `首次同步查重进度失败，已保留任务；将开始定时重试。${getErrorMessage(err, '')}`,
          )
          plagiarismTaskPollRef.current = setInterval(() => {
            void (async () => {
              try {
                await pollOnce()
              } catch (e) {
                if (!silent) {
                  message.warning(`进度拉取失败：${getErrorMessage(e, '请稍后重试')}`)
                }
              }
            })()
          }, 3500)
        }
      }
    })()
  }, [])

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

  const saveSingleResult = (result, forTab = null) => {
    try {
      localStorage.setItem(SINGLE_RESULT_KEY, JSON.stringify({
        result,
        timestamp: Date.now(),
        activeTab: forTab != null ? forTab : activeTab,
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

  // 组件加载时恢复状态（进行中的异步查重由单独 effect 处理）
  useEffect(() => {
    if (loadPendingPlagiarismTask()?.taskId) {
      return
    }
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
    if (singleResult && activeTab === 'check') {
      setCheckResult(singleResult)
    }
  }, [activeTab])

  // 刷新或从其他页面回到快检：恢复未结束的异步任务并继续轮询进度
  useEffect(() => {
    const pending = loadPendingPlagiarismTask()
    if (!pending?.taskId) return
    if (plagiarismTaskPollRef.current != null) return

    if (pending.kind === 'batch') {
      setActiveTab('check')
      setUploadMode('batch')
      setIsBatchProcessing(true)
      setBatchUploadCount(pending.fileCount || 0)
      setBatchCompletedCount(0)
      setBatchResults(new Map())
      setCurrentBatchFile('已恢复批量任务，正在同步进度…')
      void beginPlagiarismTaskPolling(pending.taskId, {
        silent: false,
        kind: 'batch',
        batchFileCount: pending.fileCount || 0,
      })
      return
    }

    const mode = pending.mode === 'llm_only' ? 'llm_only' : 'mixed'
    setActiveTab('check')
    setPlagiarismCheckMode(mode)
    setUploadingFile(pending.filename || '查重任务')
    setLoading(true)
    setStreamProgress({
      progress: 0,
      message: '已恢复未完成任务，正在同步进度…',
      status: 'active',
    })
    void beginPlagiarismTaskPolling(pending.taskId, {
      silent: false,
      fileLabel: pending.filename,
      checkMode: mode,
      kind: 'single',
    })
  }, [beginPlagiarismTaskPolling])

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
      setActiveTab('check')
      // 清理之前的批量状态，确保单个文件查重结果不被批量结果干扰
      setBatchResults(new Map())
      setBatchUploadCount(0)
      setBatchCompletedCount(0)
      setCurrentBatchFile(null)
      clearBatchState() // 清理本地存储的批量状态
      clearPendingPlagiarismTask()

      setLoading(true)
      setUploadProgress(0)
      setUploadingFile(file.name)
      setStreamProgress({ progress: 0, message: '开始上传文件...', status: 'active' })
      message.info(
        plagiarismCheckMode === 'llm_only'
          ? `已提交纯大模型异步查重任务：${file.name}`
          : `开始上传文件：${file.name}`
      )
    }

    let deferLoadingReset = false

    try {
      if (plagiarismTaskPollRef.current != null) {
        clearInterval(plagiarismTaskPollRef.current)
        plagiarismTaskPollRef.current = null
      }

      const useAsyncLlm = plagiarismCheckMode === 'llm_only'

      // 说明：混合模式的 /quick-check/similarity 为同步计算，
      // 旧版 SSE 进度流与真实过程没有绑定，容易造成“伪进度”。
      // 为避免误导，这里不再为 mixed 模式启动 SSE 进度监听。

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
          ? '/quick-check/similarity-llm-only/async'
          : '/quick-check/similarity/async'
      if (plagiarismCheckMode === 'mixed') {
        formData.append('use_vector', String(!!useVector))
        formData.append('use_reranker', String(!!useReranker))
        formData.append('use_llm_judge', String(!!useLLMJudge))
      }

      const config = {
        headers: {},
        timeout: useAsyncLlm ? 120000 : 900000, // 纯大模型：仅上传+建任务；混合查重可较长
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

      if (useAsyncLlm || plagiarismCheckMode === 'mixed') {
        const taskId = response.data?.task_id
        if (!taskId) {
          throw new Error('未返回 task_id')
        }
        deferLoadingReset = true
        savePendingPlagiarismTask({
          taskId,
          mode: plagiarismCheckMode,
          filename: file.name,
        })
        if (!silent) {
          setStreamProgress({
            progress: 0,
            message: response.data?.status === 'pending' ? '任务已提交，排队执行…' : '处理中…',
            status: 'active',
          })
        }

        await beginPlagiarismTaskPolling(taskId, {
          silent,
          fileLabel: file.name,
          checkMode: plagiarismCheckMode,
        })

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
        clearPendingPlagiarismTask()
        message.error(`查重失败：${getErrorMessage(error, '请稍后重试')}`)
        setLoading(false)
        setUploadProgress(0)
        setUploadingFile(null)
        setStreamProgress(null)
      }
      return null
    } finally {
      if (!silent && !deferLoadingReset) {
        setLoading(false)
        setUploadProgress(0)
        setUploadingFile(null)
        setStreamProgress(null)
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
      clearPendingPlagiarismTask()

      // 发起新请求时清除缓存标记
      setIsCacheResult(false)
      setResultTimestamp(null)

      setIsBatchProcessing(true)
      setBatchUploadCount(wordFiles.length)
      setBatchResults(new Map())
      setBatchCompletedCount(0)
      setBatchRunPercent(0)
      setCurrentBatchFile('正在提交批量查重任务…')

      saveBatchState({
        isBatchProcessing: true,
        batchUploadCount: wordFiles.length,
        batchCompletedCount: 0,
        currentBatchFile: '正在提交批量查重任务…',
        batchResults: {},
      }, false)

      try {
        const formData = new FormData()
        wordFiles.forEach((file) => {
          formData.append('files', file)
        })
        formData.append('check_mode', plagiarismCheckMode)
        formData.append('use_vector', String(!!useVector))
        formData.append('use_reranker', String(!!useReranker))
        formData.append('use_llm_judge', String(!!useLLMJudge))
        formData.append('batch_compare_mode', batchCompareMode)
        if (batchCompareMode === 'vs_history' && maxDocs !== '' && maxDocs != null) {
          formData.append('max_docs', String(maxDocs))
        }

        const response = await api.post('/quick-check/similarity-batch/async', formData, {
          headers: { 'Content-Type': 'multipart/form-data' },
          timeout: 120000,
          maxContentLength: Infinity,
          maxBodyLength: Infinity,
        })

        const taskId = response.data?.task_id
        if (!taskId) {
          throw new Error('未返回 task_id')
        }

        savePendingPlagiarismTask({
          taskId,
          kind: 'batch',
          fileCount: wordFiles.length,
        })

        await beginPlagiarismTaskPolling(taskId, {
          silent: false,
          kind: 'batch',
          batchFileCount: wordFiles.length,
        })
      } catch (error) {
        console.error('批量查重失败:', error)
        setCurrentBatchFile(null)
        const errorMsg = getErrorMessage(error, '请稍后重试')
        message.error(`批量查重失败：${errorMsg}`)
        setBatchUploadCount(0)
        setBatchResults(new Map())
        setBatchCompletedCount(0)
        setBatchRunPercent(0)
        setIsBatchProcessing(false)
        clearBatchState()
        clearPendingPlagiarismTask()
      } finally {
        similarityBatchInFlightRef.current = false
      }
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

  const showGlobalSingleFileProgress =
    Boolean(streamProgress) || Boolean(uploadingFile && loading)

  return (
    <div className="quick-check-container">
        {showGlobalSingleFileProgress && (
          <Card size="small" variant="outlined" style={{ marginBottom: 16 }} title="单文件查重进度">
            {uploadingFile && loading && (
              <div style={{ marginBottom: streamProgress ? 12 : 0 }}>
                <Text>正在上传: {uploadingFile}</Text>
                <Progress percent={uploadProgress} status="active" />
              </div>
            )}
            {streamProgress && (
              <div>
                <Text type="secondary">查重进度: {streamProgress.message}</Text>
                <Progress
                  percent={streamProgress.progress}
                  status={streamProgress.status}
                  style={{ marginTop: 5 }}
                />
              </div>
            )}
          </Card>
        )}

        {isBatchProcessing && batchUploadCount > 0 && (
          <Card size="small" variant="outlined" style={{ marginBottom: 16 }} title="批量查重进度">
            <Space direction="vertical" style={{ width: '100%' }}>
              <div>
                <Text type="secondary">总文件数：{batchUploadCount}</Text>
                <br />
                <Text type="secondary">含解析、BGE 预计算与互查；百分比不是「已处理文件数」。</Text>
                {currentBatchFile && (
                  <>
                    <br />
                    <Text type="secondary">当前阶段：{currentBatchFile}</Text>
                  </>
                )}
              </div>
              <Progress
                percent={Math.min(100, Math.round(batchRunPercent))}
                status="active"
                format={(p) => `${p}%`}
              />
            </Space>
          </Card>
        )}

        <Tabs
          activeKey={activeTab}
          onChange={setActiveTab}
          className="quick-check-tabs"
          destroyOnHidden={false}
          items={[
            {
              key: 'check',
              label: (
                <>
                  <SearchOutlined /> 文档查重
                </>
              ),
              children: (
            <div>
              <PageHeader
                title="文档查重"
                subtitle="上传Word文档，系统将与历史文档库进行比对查重。支持单个文件或批量文件夹上传。"
                extra={
                  (checkResult || batchResults.size > 0) ? (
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
                  ) : null
                }
              />
              
              <div style={{ marginBottom: 20 }}>
                <Space direction="vertical" size="middle" style={{ width: '100%' }}>
                  <Space wrap align="center">
                    <Tooltip title="单文件：与历史库比对。文件夹批量可选「本批两两互查」或「每篇对历史库」；两两互查时混合模式不跑全库向量，仍按开关走重排与 LLM 终审。纯大模型：逐篇或逐对 LLM 判定。">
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
                    {uploadMode === 'batch' && (
                      <Segmented
                        size="small"
                        value={batchCompareMode}
                        onChange={setBatchCompareMode}
                        options={[
                          { value: 'mutual', label: '本批两两互查' },
                          { value: 'vs_history', label: '逐篇对历史库' },
                        ]}
                      />
                    )}
                  </Space>

                  <Collapse
                    ghost
                    size="small"
                    items={[{
                      key: 'advanced',
                      label: <span><SettingOutlined style={{ marginRight: 6 }} />高级选项</span>,
                      children: (
                        <Space wrap size={12}>
                          {plagiarismCheckMode === 'mixed' && (
                            <>
                              <Tooltip title="对互查文档切块 + 重排（CrossEncoder）；批量互查不查历史库向量索引。关闭后走文本相似度回退。">
                                <span>
                                  语义查重层 <Switch size="small" checked={useVector && useReranker} onChange={(v) => {
                                    setUseVector(v)
                                    setUseReranker(v)
                                    if (!v) setUseLLMJudge(false)
                                  }} />
                                </span>
                              </Tooltip>
                              <Tooltip title="LLM语义终审。依赖语义查重层；使用系统中启用的模型配置。">
                                <span>
                                  LLM语义终审 <Switch size="small" checked={useLLMJudge} disabled={!useVector || !useReranker} onChange={setUseLLMJudge} />
                                </span>
                              </Tooltip>
                            </>
                          )}
                          {(uploadMode === 'single' || (uploadMode === 'batch' && batchCompareMode === 'vs_history')) && (
                            <>
                              <Tooltip title={plagiarismCheckMode === 'llm_only' ? '实际逐篇 LLM 比对数量与此处一致' : '从历史库取多少条文档参与查重'}>
                                <span>对比范围：</span>
                              </Tooltip>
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
                            </>
                          )}
                        </Space>
                      ),
                    }]}
                  />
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

              {/* 单文件 / 批量进度已固定在 Tabs 上方，切换「历史文档库」或侧边栏其他菜单时仍可看到 */}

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
                const isCheckTab = activeTab === 'check'
                const hasResults = batchResults.size > 0
                const shouldShow = isCheckTab && hasResults && !isBatchProcessing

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
                            {formatApiDateTimeChina(resultTimestamp)}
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
            </div>
              ),
            },
            {
              key: 'history',
              label: (
                <>
                  <DatabaseOutlined /> 历史文档库
                </>
              ),
              children: (
            <Card title="历史文档库" variant="borderless">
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
                  <span style={{ color: 'var(--color-text-tertiary)' }}>相似度超过此值视为重复，拒绝上传</span>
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
                      render: (v) => (v ? formatApiDateTimeChina(v) : '-'),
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
              ),
            },
          ]}
        />
    </div>
  )
}

export default QuickCheck

