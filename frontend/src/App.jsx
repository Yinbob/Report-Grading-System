import React from 'react'
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import TeacherLayout from './layouts/TeacherLayout'

function App() {
  return (
    <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Routes>
        <Route
          path="/teacher/*"
          element={<TeacherLayout />}
        />
        <Route path="/" element={<Navigate to="/teacher/grading" replace />} />
      </Routes>
    </BrowserRouter>
  )
}

export default App

