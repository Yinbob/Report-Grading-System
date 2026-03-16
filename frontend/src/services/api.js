import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 60000,
})

export function getErrorMessage(error, fallback = '未知错误') {
  if (!error || !error.response) return error?.message || fallback
  const data = error.response.data
  if (!data) return fallback
  const msg = data.error?.message ?? data.detail
  if (msg == null) return fallback
  if (typeof msg === 'string') return msg
  if (msg.message) return msg.message
  return fallback
}

api.interceptors.response.use(
  (res) => res,
  (error) => {
    const status = error.response?.status
    const msg = getErrorMessage(error, '请求失败，请稍后重试')
    if (status === 401 || status === 403) {
      console.warn(`[API] ${status}: ${msg}`)
    } else if (status >= 500) {
      console.error(`[API] ${status}: ${msg}`)
    }
    return Promise.reject(error)
  }
)

export default api
