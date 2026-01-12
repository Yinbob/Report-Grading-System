import React, { createContext, useState, useEffect, useContext } from 'react'
import { message } from 'antd'
import axios from 'axios'
import api from '../services/api'

const AuthContext = createContext()

export const useAuth = () => {
  const context = useContext(AuthContext)
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider')
  }
  return context
}

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)
  // 使用 sessionStorage 替代 localStorage，实现每个标签页独立登录
  const [token, setToken] = useState(sessionStorage.getItem('token'))
  const [isLoggingIn, setIsLoggingIn] = useState(false) // Flag to prevent loadUser during login
  const [isRefreshing, setIsRefreshing] = useState(false) // Flag to prevent multiple refresh attempts

  // 初始化时检查是否有 token，如果有就加载用户
  useEffect(() => {
    const initAuth = async () => {
      const storedToken = sessionStorage.getItem('token')
      if (storedToken) {
        // 如果有 token，尝试加载用户（API 拦截器会自动处理 token 刷新）
        // 注意：这里不检查 user，因为初始化时 user 肯定是 null
        if (!isLoggingIn) {
          await loadUser()
        } else {
          setLoading(false)
        }
      } else {
        setLoading(false)
      }
    }
    initAuth()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []) // 只在组件挂载时执行一次

  // 当 token 变化时（比如登录后），如果有 token 但没有 user，加载用户
  useEffect(() => {
    if (token && !user && !isLoggingIn) {
      loadUser()
    } else if (!token && !user) {
      setLoading(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, isLoggingIn])

  // 监听页面可见性变化，当页面重新可见时检查是否需要重新加载用户
  useEffect(() => {
    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        const storedToken = sessionStorage.getItem('token')
        // 如果页面重新可见，有 token 但没有 user，尝试加载用户
        // 这可以处理切换标签页的情况
        if (storedToken && !user && !isLoggingIn && !loading) {
          loadUser()
        }
      }
    }

    document.addEventListener('visibilitychange', handleVisibilityChange)
    return () => {
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user, isLoggingIn, loading])

  const loadUser = async () => {
    try {
      setLoading(true)
      // API 拦截器会自动处理 token 刷新，这里只需要调用 API
      const response = await api.get('/users/profile')
      
      // 确保 token state 与 sessionStorage 同步（拦截器可能已经刷新了 token）
      const currentToken = sessionStorage.getItem('token')
      if (currentToken) {
        setToken(currentToken)
      }
      
      // Ensure role is a string for consistent comparison
      const userData = response.data
      const normalizedRole = typeof userData.role === 'string' 
        ? userData.role 
        : (userData.role?.value || userData.role || '')
      
      setUser({
        ...userData,
        role: normalizedRole
      })
    } catch (error) {
      console.error('Failed to load user:', error)
      // API 拦截器已经处理了 401 刷新逻辑
      // 如果还是失败（比如 refresh token 也过期了），拦截器会清除 token 并跳转登录
      // 这里只需要清除本地状态
      const currentToken = sessionStorage.getItem('token')
      if (!currentToken) {
        // token 已被拦截器清除，同步状态
        setToken(null)
        setUser(null)
      }
    } finally {
      setLoading(false)
    }
  }

  // 这个函数保留给外部调用（如果需要的话），但主要的刷新逻辑在 API 拦截器中
  const refreshAccessToken = async () => {
    const refreshToken = sessionStorage.getItem('refresh_token')
    if (!refreshToken || isRefreshing) {
      return null
    }

    try {
      setIsRefreshing(true)
      const response = await axios.post('/api/auth/refresh-token', {
        refresh_token: refreshToken
      }, {
        timeout: 30000
      })
      const { access_token } = response.data
      
      sessionStorage.setItem('token', access_token)
      api.defaults.headers.common['Authorization'] = `Bearer ${access_token}`
      setToken(access_token)
      
      return access_token
    } catch (error) {
      console.error('Token refresh failed:', error)
      // Refresh token 也过期了，清除所有认证信息
      sessionStorage.removeItem('token')
      sessionStorage.removeItem('refresh_token')
      setToken(null)
      setUser(null)
      delete api.defaults.headers.common['Authorization']
      return null
    } finally {
      setIsRefreshing(false)
    }
  }

  const login = async (username, password, role) => {
    try {
      setIsLoggingIn(true) // Prevent loadUser from running
      
      const response = await api.post('/auth/login', {
        username,
        password,
        role
      })
      const { access_token, refresh_token, user: userData } = response.data
      
      console.log('Login response:', { access_token: access_token ? 'present' : 'missing', userData })
      
      // Ensure role is a string
      const normalizedUser = {
        ...userData,
        role: typeof userData.role === 'string' ? userData.role : (userData.role?.value || userData.role || '')
      }
      
      console.log('Normalized user:', normalizedUser)
      
      // Store both tokens in sessionStorage (每个标签页独立)
      sessionStorage.setItem('token', access_token)
      if (refresh_token) {
        sessionStorage.setItem('refresh_token', refresh_token)
      }
      api.defaults.headers.common['Authorization'] = `Bearer ${access_token}`
      
      // Set user state BEFORE setting token to prevent loadUser from running
      setUser(normalizedUser)
      setLoading(false) // Ensure loading is false
      
      // Set token after user is set to prevent immediate loadUser call
      setToken(access_token)
      
      // Clear login flag after a short delay
      setTimeout(() => {
        setIsLoggingIn(false)
      }, 1000)
      
      console.log('User state set, token set')
      
      message.success('登录成功')
      return { success: true, role: normalizedUser.role }
    } catch (error) {
      console.error('Login error:', error)
      setIsLoggingIn(false) // Clear flag on error
      message.error(error.response?.data?.detail || '登录失败')
      return { success: false }
    }
  }

  const logout = () => {
    sessionStorage.removeItem('token')
    sessionStorage.removeItem('refresh_token')
    setToken(null)
    setUser(null)
    delete api.defaults.headers.common['Authorization']
    message.success('已退出登录')
  }

  useEffect(() => {
    if (token) {
      api.defaults.headers.common['Authorization'] = `Bearer ${token}`
    }
  }, [token])

  return (
    <AuthContext.Provider value={{ user, loading, login, logout, token, refreshAccessToken }}>
      {children}
    </AuthContext.Provider>
  )
}

