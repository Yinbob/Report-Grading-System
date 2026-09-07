import React, { useState, useMemo, Suspense, lazy } from 'react'
import { Routes, Route, Navigate, useNavigate, useLocation } from 'react-router-dom'
import { Layout, Menu, Avatar, Dropdown, Spin, Button } from 'antd'
import {
  EditOutlined,
  BarChartOutlined,
  SettingOutlined,
  UserOutlined,
  SearchOutlined,
  DatabaseOutlined,
  MenuOutlined,
  MoonOutlined,
  SunOutlined,
} from '@ant-design/icons'
import ErrorBoundary from '../components/ErrorBoundary'
import { PageSkeleton } from '../components/PageSkeleton'
import { useTheme } from '../main'

const GradingCenter = lazy(() => import('../pages/teacher/GradingCenter'))
const GradingWorkspace = lazy(() => import('../pages/teacher/GradingWorkspace'))
const Analytics = lazy(() => import('../pages/teacher/Analytics'))
const RuleConfig = lazy(() => import('../pages/teacher/RuleConfig'))
const LLMConfig = lazy(() => import('../pages/teacher/LLMConfig'))
const DatabaseConfig = lazy(() => import('../pages/teacher/DatabaseConfig'))
const QuickCheck = lazy(() => import('../pages/QuickCheck'))
const Profile = lazy(() => import('../pages/Profile'))

const { Header, Sider, Content } = Layout

const TeacherLayout = () => {
  const navigate = useNavigate()
  const location = useLocation()
  const user = { name: '用户' }
  const [collapsed, setCollapsed] = useState(false)
  const { theme, toggleTheme } = useTheme()

  const menuItems = useMemo(() => [
    { key: '/teacher/grading', icon: <EditOutlined />, label: '批改中心' },
    { key: '/teacher/analytics', icon: <BarChartOutlined />, label: '数据统计' },
    { key: '/teacher/quick-check', icon: <SearchOutlined />, label: '快速查重' },
    { key: '/teacher/rules', icon: <SettingOutlined />, label: '规则配置' },
    { key: '/teacher/llm-config', icon: <SettingOutlined />, label: '大模型配置' },
    { key: '/teacher/database-config', icon: <DatabaseOutlined />, label: '数据库配置' },
  ], [])

  const menuSelectedKeys = useMemo(() => {
    const path = location.pathname
    const keys = menuItems
      .map((i) => i.key)
      .filter((key) => path === key || path.startsWith(`${key}/`))
    if (keys.length === 0) return []
    keys.sort((a, b) => b.length - a.length)
    return [keys[0]]
  }, [location.pathname, menuItems])

  const handleUserMenuClick = ({ key }) => {
    if (key === 'profile') navigate('/teacher/profile')
  }

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Header
        style={{
          background: 'var(--glass-bg)',
          backdropFilter: 'blur(var(--glass-blur))',
          WebkitBackdropFilter: 'blur(var(--glass-blur))',
          borderBottom: '1px solid var(--glass-border)',
          boxShadow: 'var(--glass-shadow)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '0 24px',
          height: 56,
          lineHeight: '56px',
          position: 'sticky',
          top: 0,
          zIndex: 100,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <Button
            type="text"
            icon={<MenuOutlined />}
            onClick={() => setCollapsed(!collapsed)}
            style={{
              fontSize: 18,
              display: 'none',
            }}
            className="menu-trigger-btn"
          />
          <span
            style={{
              fontSize: 16,
              fontWeight: 600,
              color: 'var(--color-text-primary)',
              letterSpacing: '-0.01em',
            }}
          >
            课程批改系统
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
          <Button
            type="text"
            icon={theme === 'light' ? <MoonOutlined /> : <SunOutlined />}
            onClick={toggleTheme}
            style={{ fontSize: 18 }}
            title={theme === 'light' ? '切换到深色模式' : '切换到浅色模式'}
          />
          <Dropdown
            menu={{ items: [{ key: 'profile', icon: <UserOutlined />, label: '个人信息' }], onClick: handleUserMenuClick }}
            placement="bottomRight"
          >
            <div style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 8 }}>
              <Avatar size={28} icon={<UserOutlined />} style={{ backgroundColor: 'var(--color-primary)' }} />
              <span style={{ fontSize: 14, color: 'var(--color-text-secondary)' }}>{user?.name}</span>
            </div>
          </Dropdown>
        </div>
      </Header>

      <Layout>
        <Sider
          width={220}
          breakpoint="lg"
          collapsedWidth={0}
          trigger={null}
          collapsible
          collapsed={collapsed}
          onCollapse={setCollapsed}
          style={{
            background: 'var(--glass-bg)',
            backdropFilter: 'blur(var(--glass-blur))',
            WebkitBackdropFilter: 'blur(var(--glass-blur))',
            borderRight: '1px solid var(--glass-border)',
          }}
        >
          <Menu
            mode="inline"
            selectedKeys={menuSelectedKeys}
            items={menuItems}
            onClick={({ key }) => {
              navigate(key)
              if (collapsed) setCollapsed(false)
            }}
            style={{ height: '100%', borderRight: 0, paddingTop: 8, background: 'transparent' }}
          />
        </Sider>

        <Layout style={{ background: 'var(--color-bg-layout)' }}>
          <Content style={{ padding: 24, minHeight: 'calc(100vh - 56px)' }}>
            <div className="page-transition-wrapper">
              <ErrorBoundary>
                <Suspense fallback={<PageSkeleton />}>
                  <Routes>
                    <Route path="grading" element={<GradingCenter />} />
                    <Route path="grading/document/:documentId" element={<GradingWorkspace />} />
                    <Route path="grading/batch/:batchResultId" element={<GradingWorkspace />} />
                    <Route path="analytics" element={<Analytics />} />
                    <Route path="quick-check" element={<QuickCheck />} />
                    <Route path="rules" element={<RuleConfig />} />
                    <Route path="llm-config" element={<LLMConfig />} />
                    <Route path="database-config" element={<DatabaseConfig />} />
                    <Route path="profile" element={<Profile />} />
                    <Route path="" element={<Navigate to="/teacher/grading" replace />} />
                  </Routes>
                </Suspense>
              </ErrorBoundary>
            </div>
          </Content>
        </Layout>
      </Layout>

      <style>{`
        @media (max-width: 991px) {
          .menu-trigger-btn {
            display: inline-flex !important;
          }
        }
      `}</style>
    </Layout>
  )
}

export default TeacherLayout
