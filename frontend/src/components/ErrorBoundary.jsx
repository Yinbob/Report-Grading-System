import React from 'react'
import { Button, Result } from 'antd'

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { hasError: false, error: null }
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error }
  }

  componentDidCatch(error, errorInfo) {
    console.error('[ErrorBoundary]', error, errorInfo)
  }

  render() {
    if (this.state.hasError) {
      return (
        <Result
          status="500"
          title="页面出现异常"
          subTitle={this.state.error?.message || '渲染过程中发生了未知错误，请刷新页面重试。'}
          extra={
            <Button
              type="primary"
              onClick={() => {
                this.setState({ hasError: false, error: null })
                window.location.reload()
              }}
            >
              重新加载
            </Button>
          }
        />
      )
    }
    return this.props.children
  }
}
