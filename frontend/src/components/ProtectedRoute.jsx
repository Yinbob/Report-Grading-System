import React from 'react'
import { Navigate } from 'react-router-dom'
import { Spin } from 'antd'
import { useAuth } from '../contexts/AuthContext'

const ProtectedRoute = ({ children, role }) => {
  const { user, loading } = useAuth()

  console.log('ProtectedRoute check:', { user, loading, requiredRole: role })

  if (loading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100vh' }}>
        <Spin size="large" />
      </div>
    )
  }

  if (!user) {
    console.log('No user, redirecting to login')
    return <Navigate to="/login" replace />
  }

  // Normalize role to string for comparison
  const userRole = typeof user.role === 'string' ? user.role : (user.role?.value || user.role || '')
  console.log('Role comparison:', { userRole, requiredRole: role, match: userRole === role })
  
  if (role && userRole !== role) {
    console.log('Role mismatch, redirecting to login')
    return <Navigate to="/login" replace />
  }

  console.log('Access granted')
  return children
}

export default ProtectedRoute

