import React, { useState } from 'react'
import { Upload, Button, Card, Tabs, message, Progress, Table, Typography, Divider, Space, Tag, Collapse, Alert } from 'antd'
import { UploadOutlined, FileTextOutlined, SearchOutlined, StarOutlined, DownloadOutlined } from '@ant-design/icons'
import api from '../services/api'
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

  const handleCheckSimilarity = async (file, silent = false) => {
    const isLt100M = file.size / 1024 / 1024 < 100
    if (!isLt100M) {
      if (!silent) message.error('文档大小不能超过100MB！')
      return null
    }
    
    // 只在非批量模式下设置loading状态
    if (!silent) {
      setLoading(true)
      setUploadProgress(0)
      setUploadingFile(file.name)
      message.info(`开始上传文件：${file.name}`)
    }
    
    try {
      const formData = new FormData()
      formData.append('file', file)
      
      const config = {
        headers: {},
        timeout: 300000, // 查重操作可能需要较长时间，设置为5分钟
        onUploadProgress: (progressEvent) => {
          if (!silent && progressEvent.total) {
            const percentCompleted = Math.round((progressEvent.loaded * 100) / progressEvent.total)
            setUploadProgress(percentCompleted)
          }
        },
      }
      
      const response = await api.post('/quick-check/similarity', formData, config)
      if (!silent) {
        setCheckResult(response.data)
        message.success('查重完成！')
      }
      return response.data
    } catch (error) {
      console.error('查重失败:', error)
      if (!silent) {
        message.error(`查重失败：${error.response?.data?.detail || error.message || '请稍后重试'}`)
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

  const handleScoreDocument = async (file, silent = false) => {
    const isLt100M = file.size / 1024 / 1024 < 100
    if (!isLt100M) {
      if (!silent) message.error('文档大小不能超过100MB！')
      return null
    }
    
    // 只在非批量模式下设置loading状态
    if (!silent) {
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
      }
      return response.data
    } catch (error) {
      console.error('评分失败:', error)
      if (!silent) {
        message.error(`评分失败：${error.response?.data?.detail || error.message || '请稍后重试'}`)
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

  const handleBatchUpload = async (files) => {
    // 防止重复提交
    if (isBatchProcessing) {
      console.log('批量处理正在进行中，跳过此次请求')
      return
    }
    
    const wordFiles = files.filter(file => {
      const isLt100M = file.size / 1024 / 1024 < 100
      return isLt100M
    })
    
    if (wordFiles.length === 0) {
      message.error('未找到符合条件的Word文档！')
      return
    }
    
    // 批量查重：使用批量API，让文件之间互相比较
    if (activeTab === 'check') {
      setIsBatchProcessing(true)
      setBatchUploadCount(wordFiles.length)
      setBatchResults(new Map())
      setBatchCompletedCount(0)
      setCurrentBatchFile('正在批量查重...')
      
      try {
        const formData = new FormData()
        wordFiles.forEach(file => {
          formData.append('files', file)
        })
        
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
        const results = response.data
        if (!results || typeof results !== 'object') {
          throw new Error('返回结果格式错误')
        }
        
        const newResults = new Map()
        Object.keys(results).forEach(filename => {
          newResults.set(filename, results[filename])
        })
        
        setBatchResults(newResults)
        setBatchCompletedCount(wordFiles.length)
        setCurrentBatchFile('批量查重完成')
      } catch (error) {
        console.error('批量查重失败:', error)
        setCurrentBatchFile(null)
        const errorMsg = error.response?.data?.detail || error.message || '请稍后重试'
        console.error('错误详情:', errorMsg)
        message.error(`批量查重失败：${errorMsg}`)
        // 重置状态
        setBatchUploadCount(0)
        setBatchResults(new Map())
        setBatchCompletedCount(0)
      } finally {
        setIsBatchProcessing(false)
      }
    } else {
      // 批量评分：仍然使用逐个处理的方式
      setBatchUploadCount(wordFiles.length)
      setBatchResults(new Map())
      setBatchCompletedCount(0)
      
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
      message.error('导出失败：' + (error.response?.data?.detail || error.message))
    }
  }

  const similarityColumns = [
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
    {
      title: '相似度',
      dataIndex: 'similarity',
      key: 'similarity',
      width: 200,
      render: (text) => (
        <Space>
          <Progress 
            percent={text} 
            size="small" 
            status={text > 80 ? 'exception' : text > 30 ? 'active' : 'normal'} 
            style={{ width: 100 }}
          />
          <Text strong>{text}%</Text>
        </Space>
      ),
    },
    {
      title: '相似片段数',
      dataIndex: 'similar_segments',
      key: 'similar_segments',
      width: 120,
      render: (segments) => segments?.length || 0,
    },
  ]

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
                  支持上传任意格式文件，单个文件大小不超过 100MB
                </p>
              </Upload>
              
              {uploadingFile && (
                <div style={{ marginTop: 20 }}>
                  <Text>正在上传: {uploadingFile}</Text>
                  <Progress percent={uploadProgress} status="active" />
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
                  <Card title="查重结果" extra={<Tag color="blue">共检查 {checkResult.total_docs_checked} 个文档</Tag>}>
                    <Table
                      columns={similarityColumns}
                      dataSource={checkResult.results || []}
                      rowKey="doc_id"
                      pagination={{ pageSize: 10 }}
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
                  </Card>
                </div>
              )}

              {/* 批量查重结果 */}
              {uploadMode === 'batch' && batchResults.size > 0 && batchCompletedCount >= batchUploadCount && (
                <div style={{ marginTop: 20 }}>
                  <Card 
                    title="批量查重结果" 
                    extra={<Tag color="blue">共处理 {batchResults.size} 个文件</Tag>}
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
                  支持上传任意格式文件，单个文件大小不超过 100MB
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
                      <Button 
                        type="primary" 
                        icon={<DownloadOutlined />}
                        onClick={handleExportScore}
                      >
                        导出Word文档
                      </Button>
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

