export function downloadBlob(response, filename) {
  const url = window.URL.createObjectURL(new Blob([response.data]))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  window.URL.revokeObjectURL(url)
}

export async function downloadFromApi(apiInstance, url, filename, options = {}) {
  const { method = 'POST', data, timeout } = options
  const response = await apiInstance({
    method,
    url,
    data,
    responseType: 'blob',
    timeout: timeout || 60000,
  })
  downloadBlob(response, filename)
}
