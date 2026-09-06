import React from 'react'
import { Upload, Button, message as antMessage } from 'antd'
import { InboxOutlined, UploadOutlined } from '@ant-design/icons'
import { validateFile } from '../utils/fileValidation'

const { Dragger } = Upload

export default function UploadZone({
  mode = 'single',
  accept = '.doc,.docx',
  maxSizeMB,
  onUpload,
  onBatchUpload,
  tip,
  disabled = false,
}) {
  const beforeUpload = (file) => {
    const validation = validateFile(file, accept, maxSizeMB)
    if (!validation.valid) {
      antMessage.error(validation.message)
      return Upload.LIST_IGNORE
    }
    return false
  }

  const handleChange = (info) => {
    const { fileList } = info
    if (mode === 'single') {
      const file = fileList[fileList.length - 1]
      if (file && file.status === undefined && onUpload) {
        onUpload(file)
      }
    }
  }

  const handleBatchChange = (info) => {
    const { fileList } = info
    if (onBatchUpload) {
      onBatchUpload(fileList)
    }
  }

  const uploadProps = {
    name: 'file',
    multiple: mode === 'batch',
    directory: mode === 'batch',
    accept,
    beforeUpload,
    onChange: mode === 'batch' ? handleBatchChange : handleChange,
    showUploadList: false,
    disabled,
  }

  if (mode === 'single') {
    return (
      <Dragger {...uploadProps}>
        <p className="ant-upload-drag-icon">
          <InboxOutlined />
        </p>
        <p className="ant-upload-text">点击或拖拽文件到此区域上传</p>
        <p className="ant-upload-hint">
          {tip || `支持 ${accept} 格式文件`}
        </p>
      </Dragger>
    )
  }

  return (
    <div>
      <Dragger {...uploadProps}>
        <p className="ant-upload-drag-icon">
          <InboxOutlined />
        </p>
        <p className="ant-upload-text">点击或拖拽文件夹到此区域上传</p>
        <p className="ant-upload-hint">
          {tip || `支持 ${accept} 格式，可上传整个文件夹`}
        </p>
      </Dragger>
      <div style={{ marginTop: 12, textAlign: 'center' }}>
        <Upload
          {...uploadProps}
          directory={undefined}
        >
          <Button icon={<UploadOutlined />}>选择文件</Button>
        </Upload>
      </div>
    </div>
  )
}
