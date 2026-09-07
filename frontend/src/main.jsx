import React, { useState, useEffect, createContext, useContext } from 'react'
import ReactDOM from 'react-dom/client'
import { ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import App from './App'
import './index.css'

// 创建主题Context
const ThemeContext = createContext()

export const useTheme = () => useContext(ThemeContext)

const ThemeProvider = ({ children }) => {
  const [theme, setTheme] = useState(() => {
    // 从localStorage读取主题偏好
    const savedTheme = localStorage.getItem('theme')
    return savedTheme || 'light'
  })

  useEffect(() => {
    // 设置data-theme属性
    document.documentElement.setAttribute('data-theme', theme)
    // 保存到localStorage
    localStorage.setItem('theme', theme)
  }, [theme])

  const toggleTheme = () => {
    setTheme(prev => prev === 'light' ? 'dark' : 'light')
  }

  return (
    <ThemeContext.Provider value={{ theme, toggleTheme }}>
      {children}
    </ThemeContext.Provider>
  )
}

// 根据主题获取Ant Design主题配置
const getAntdTheme = (theme) => {
  if (theme === 'dark') {
    return {
      token: {
        colorPrimary: '#818CF8',
        colorSuccess: '#34D399',
        colorWarning: '#FBBF24',
        colorError: '#F87171',
        colorInfo: '#60A5FA',
        borderRadius: 8,
        fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif",
        fontSize: 14,
        colorBgLayout: '#0F0F0F',
        colorBgContainer: '#1A1A1A',
        colorTextSecondary: '#A3A3A3',
        colorTextTertiary: '#737373',
        colorBorder: '#404040',
        colorText: '#F5F5F5',
      },
      components: {
        Card: {
          paddingLG: 20,
          borderRadiusLG: 12,
        },
        Table: {
          cellPaddingBlockSM: 8,
          headerBg: '#262626',
        },
        Button: {
          borderRadius: 8,
          contentFontSize: 14,
        },
        Input: {
          borderRadius: 8,
        },
        Select: {
          borderRadius: 8,
        },
        Modal: {
          borderRadiusLG: 12,
        },
      },
    }
  }

  return {
    token: {
      colorPrimary: '#4F46E5',
      colorSuccess: '#10B981',
      colorWarning: '#F59E0B',
      colorError: '#EF4444',
      colorInfo: '#3B82F6',
      borderRadius: 8,
      fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif",
      fontSize: 14,
      colorBgLayout: '#F8FAFC',
      colorBgContainer: '#FFFFFF',
      colorTextSecondary: '#64748B',
      colorTextTertiary: '#94A3B8',
      colorBorder: '#E2E8F0',
      colorText: '#1E293B',
    },
    components: {
      Card: {
        paddingLG: 20,
        borderRadiusLG: 12,
      },
      Table: {
        cellPaddingBlockSM: 8,
        headerBg: '#F8FAFC',
      },
      Button: {
        borderRadius: 8,
        contentFontSize: 14,
      },
      Input: {
        borderRadius: 8,
      },
      Select: {
        borderRadius: 8,
      },
      Modal: {
        borderRadiusLG: 12,
      },
    },
  }
}

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <ThemeProvider>
      <ThemeConsumer />
    </ThemeProvider>
  </React.StrictMode>,
)

function ThemeConsumer() {
  const { theme } = useTheme()
  const antdTheme = getAntdTheme(theme)

  return (
    <ConfigProvider locale={zhCN} theme={antdTheme}>
      <App />
    </ConfigProvider>
  )
}
