"""
Run script for development
"""
import uvicorn
import sys

# 确保输出不被缓冲去   
if __name__ == "__main__":
    # 设置标准输出和错误输出不缓冲
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
    
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        log_level="info",
        timeout_keep_alive=300,  # 增加keep-alive超时时间
        limit_concurrency=100,  # 限制并发连接数
        limit_max_requests=1000,  # 限制最大请求数
    )

