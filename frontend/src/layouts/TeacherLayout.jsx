import React from 'react'
import { Routes, Route, Navigate } from 'react-router-dom'
import { Layout, Menu, Avatar, Dropdown, Badge } from 'antd'
import {
  EditOutlined,
  BarChartOutlined,
  SettingOutlined,
  UserOutlined,
  LogoutOutlined,
  BellOutlined,
  SearchOutlined,
  FileTextOutlined
} from '@ant-design/icons'
import { useNavigate, useLocation } from 'react-router-dom'
// 已移除认证依赖
// 已删除 Dashboard, AssignmentManagement, CreateAssignment, AssignmentDetail
import GradingCenter from '../pages/teacher/GradingCenter'
import GradingWorkspace from '../pages/teacher/GradingWorkspace'
import BatchGradingWorkspace from '../pages/teacher/BatchGradingWorkspace'
import Analytics from '../pages/teacher/Analytics'
import RuleConfig from '../pages/teacher/RuleConfig'
import LLMConfig from '../pages/teacher/LLMConfig'
import DocumentManagement from '../pages/teacher/DocumentManagement'
import QuickCheck from '../pages/QuickCheck'
import Profile from '../pages/Profile'

const { Header, Sider, Content } = Layout

const TeacherLayout = () => {
  const navigate = useNavigate()
  const location = useLocation()
  // 已移除用户认证
  const user = { name: '用户' }  // 默认用户信息
  const logout = () => {}  // 空函数

  const menuItems = [
    {
      key: '/teacher/documents',
      icon: <FileTextOutlined />,
      label: '文档管理',
    },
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
  ]

  const handleUserMenuClick = ({ key }) => {
    if (key === 'profile') {
      navigate('/teacher/profile')
    } else if (key === 'logout') {
      // 已移除登录功能，退出功能已禁用
      // logout()
      // navigate('/login')
    }
  }

  const userMenuItems = [
    {
      key: 'profile',
      icon: <UserOutlined />,
      label: '个人信息',
    },
    {
      type: 'divider',
    },
    {
      key: 'logout',
      icon: <LogoutOutlined />,
      label: '退出登录',
    },
  ]

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Header style={{ background: '#001529', padding: '0 24px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div style={{ color: '#fff', fontSize: '20px', fontWeight: 'bold' }}>
          课程批改系统
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '16px' }}>
          <Badge count={0}>
            <BellOutlined style={{ color: '#fff', fontSize: '20px', cursor: 'pointer' }} />
          </Badge>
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
            selectedKeys={[location.pathname]}
            items={menuItems}
            onClick={({ key }) => navigate(key)}
            style={{ height: '100%', borderRight: 0 }}
          />
        </Sider>
        <Content style={{ padding: '24px', background: '#f0f2f5' }}>
          <Routes>
            <Route path="documents" element={<DocumentManagement />} />
            <Route path="grading" element={<GradingCenter />} />
            <Route path="grading/:id" element={<GradingWorkspace />} />
            <Route path="grading/document/:documentId" element={<GradingWorkspace />} />
            <Route path="grading/batch/:batchResultId" element={<GradingWorkspace />} />
            <Route path="analytics" element={<Analytics />} />
            <Route path="quick-check" element={<QuickCheck />} />
            <Route path="rules" element={<RuleConfig />} />
            <Route path="llm-config" element={<LLMConfig />} />
            <Route path="profile" element={<Profile />} />
            <Route path="" element={<Navigate to="/teacher/documents" replace />} />
          </Routes>
        </Content>
      </Layout>
    </Layout>
  )
}

export default TeacherLayout

