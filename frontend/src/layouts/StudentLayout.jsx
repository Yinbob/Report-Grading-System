import React from 'react'
import { Routes, Route, Navigate } from 'react-router-dom'
import { Layout, Menu, Avatar, Dropdown, Badge } from 'antd'
import {
  FileTextOutlined,
  HistoryOutlined,
  TeamOutlined,
  UserOutlined,
  LogoutOutlined,
  BellOutlined
} from '@ant-design/icons'
import { useNavigate, useLocation } from 'react-router-dom'
import { useAuth } from '../contexts/AuthContext'
import StudentAssignments from '../pages/student/StudentAssignments'
import SubmissionDetail from '../pages/student/SubmissionDetail'
import GradingResult from '../pages/student/GradingResult'
import History from '../pages/student/History'
// 已删除 MyClasses 页面
import Profile from '../pages/Profile'

const { Header, Sider, Content } = Layout

const StudentLayout = () => {
  const navigate = useNavigate()
  const location = useLocation()
  const { user, logout } = useAuth()

  const menuItems = [
    {
      key: '/student/assignments',
      icon: <FileTextOutlined />,
      label: '我的作业',
    },
    {
      key: '/student/history',
      icon: <HistoryOutlined />,
      label: '历史批改',
    },
    // 已删除我的班级菜单项
  ]

  const handleUserMenuClick = ({ key }) => {
    if (key === 'profile') {
      navigate('/student/profile')
    } else if (key === 'logout') {
      logout()
      navigate('/login')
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
            <Route path="assignments" element={<StudentAssignments />} />
            <Route path="assignments/:id" element={<SubmissionDetail />} />
            <Route path="assignments/:id/result" element={<GradingResult />} />
            <Route path="history" element={<History />} />
            {/* 已删除 classes 路由 */}
            <Route path="profile" element={<Profile />} />
            <Route path="" element={<Navigate to="/student/assignments" replace />} />
          </Routes>
        </Content>
      </Layout>
    </Layout>
  )
}

export default StudentLayout

