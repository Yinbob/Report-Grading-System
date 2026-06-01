import React, { useMemo, Suspense, lazy } from 'react'
import { Routes, Route, Navigate, useNavigate, useLocation } from 'react-router-dom'
import { Layout, Menu, Avatar, Dropdown, Spin } from 'antd'
import {
  EditOutlined,
  BarChartOutlined,
  SettingOutlined,
  UserOutlined,
  SearchOutlined,
  DatabaseOutlined,
} from '@ant-design/icons'

const GradingCenter = lazy(() => import('../pages/teacher/GradingCenter'))
const GradingWorkspace = lazy(() => import('../pages/teacher/GradingWorkspace'))
const Analytics = lazy(() => import('../pages/teacher/Analytics'))
const RuleConfig = lazy(() => import('../pages/teacher/RuleConfig'))
const LLMConfig = lazy(() => import('../pages/teacher/LLMConfig'))
const DatabaseConfig = lazy(() => import('../pages/teacher/DatabaseConfig'))
const QuickCheck = lazy(() => import('../pages/QuickCheck'))
const Profile = lazy(() => import('../pages/Profile'))

const PageFallback = () => (
  <div style={{ display: 'flex', justifyContent: 'center', padding: 48 }}>
    <Spin size="large" />
  </div>
)

const { Header, Sider, Content } = Layout

const TeacherLayout = () => {
  const navigate = useNavigate()
  const location = useLocation()
  const user = { name: '用户' }

  const menuItems = useMemo(() => [
    {
      key: '/teacher/grading',
      icon: <EditOutlined />,
      label: '批改中心',
    },
    {
      key: '/teacher/analytics',
      icon: <BarChartOutlined />,
      label: '数据统计',
    },
    {
      key: '/teacher/quick-check',
      icon: <SearchOutlined />,
      label: '快速查重',
    },
    {
      key: '/teacher/rules',
      icon: <SettingOutlined />,
      label: '规则配置',
    },
    {
      key: '/teacher/llm-config',
      icon: <SettingOutlined />,
      label: '大模型配置',
    },
    {
      key: '/teacher/database-config',
      icon: <DatabaseOutlined />,
      label: '数据库配置',
    },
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
    if (key === 'profile') {
      navigate('/teacher/profile')
    }
  }

  const userMenuItems = [
    {
      key: 'profile',
      icon: <UserOutlined />,
      label: '个人信息',
    },
  ]

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Header style={{ background: '#001529', padding: '0 24px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div style={{ color: '#fff', fontSize: '20px', fontWeight: 'bold' }}>
          课程批改系统
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '16px' }}>
          <Dropdown menu={{ items: userMenuItems, onClick: handleUserMenuClick }} placement="bottomRight">
            <div style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: '8px' }}>
              <Avatar icon={<UserOutlined />} />
              <span style={{ color: '#fff' }}>{user?.name}</span>
            </div>
          </Dropdown>
        </div>
      </Header>
      <Layout>
        <Sider width={200} style={{ background: '#fff' }}>
          <Menu
            mode="inline"
            selectedKeys={menuSelectedKeys}
            items={menuItems}
            onClick={({ key }) => navigate(key)}
            style={{ height: '100%', borderRight: 0 }}
          />
        </Sider>
        <Content style={{ padding: '24px', background: '#f0f2f5' }}>
          <Suspense fallback={<PageFallback />}>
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
        </Content>
      </Layout>
    </Layout>
  )
}

export default TeacherLayout