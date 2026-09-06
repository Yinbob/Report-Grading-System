export function validateFile(file, accept = '.doc,.docx', maxSizeMB) {
  const maxSize = maxSizeMB ? maxSizeMB * 1024 * 1024 : undefined
  const ext = '.' + file.name.split('.').pop()?.toLowerCase()
  const acceptedExts = accept.split(',').map((s) => s.trim().toLowerCase())

  if (!acceptedExts.includes(ext)) {
    return { valid: false, message: `仅支持 ${accept} 格式文件` }
  }

  if (maxSize && file.size > maxSize) {
    const sizeMB = (maxSize / 1024 / 1024).toFixed(0)
    return { valid: false, message: `文件大小不能超过 ${sizeMB}MB` }
  }

  if (file.name.startsWith('~$')) {
    return { valid: false, message: '请关闭 Word 文件后再上传' }
  }

  return { valid: true }
}
