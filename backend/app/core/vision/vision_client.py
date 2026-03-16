"""
视觉大模型客户端
用于处理图片并生成文字描述
"""
import asyncio
import base64
import httpx
from typing import Optional, Dict
from pathlib import Path
from app.config import settings
from app.utils.logger import get_logger

logger = get_logger("vision_client")


class VisionClient:
    """视觉大模型客户端，用于处理图片"""
    
    def __init__(self, api_key: Optional[str] = None, api_base: Optional[str] = None, 
                 model: Optional[str] = None, timeout: Optional[int] = None):
        """
        初始化视觉大模型客户端
        
        Args:
            api_key: API密钥
            api_base: API基础URL
            model: 模型名称（支持视觉的模型，如gpt-4-vision-preview, qwen-vl-plus等）
            timeout: 请求超时时间（秒）
        """
        self.api_key = api_key or settings.LLM_API_KEY
        self.api_base = api_base or settings.LLM_API_BASE
        self.model = model or getattr(settings, 'VISION_MODEL', 'gpt-4-vision-preview')
        self.timeout = timeout or 60
        self.max_retries = getattr(settings, 'LLM_MAX_RETRIES', 3)
    
    def _image_to_base64(self, image_path: str) -> str:
        """
        将图片转换为base64编码
        
        Args:
            image_path: 图片文件路径
            
        Returns:
            base64编码的图片字符串
        """
        with open(image_path, 'rb') as image_file:
            image_data = image_file.read()
            return base64.b64encode(image_data).decode('utf-8')
    
    def _get_image_mime_type(self, image_path: str) -> str:
        """
        获取图片的MIME类型
        
        Args:
            image_path: 图片文件路径
            
        Returns:
            MIME类型字符串
        """
        ext = Path(image_path).suffix.lower()
        mime_map = {
            '.jpg': 'image/jpeg',
            '.jpeg': 'image/jpeg',
            '.png': 'image/png',
            '.gif': 'image/gif',
            '.bmp': 'image/bmp',
            '.webp': 'image/webp'
        }
        return mime_map.get(ext, 'image/jpeg')
    
    async def describe_image(self, image_path: str, context: Optional[str] = None) -> str:
        """
        使用视觉大模型描述图片内容
        
        Args:
            image_path: 图片文件路径
            context: 可选的上下文信息（如章节名称、图片标题等）
            
        Returns:
            图片的文字描述
        """
        if not self.api_key:
            logger.warning(f"API密钥未配置，跳过图片处理: {image_path}")
            return f"[图片: {Path(image_path).name}]"
        
        try:
            # 检查图片文件是否存在
            if not Path(image_path).exists():
                logger.warning(f"图片文件不存在: {image_path}")
                return f"[图片: {Path(image_path).name}]"
            
            # 转换为base64
            base64_image = self._image_to_base64(image_path)
            mime_type = self._get_image_mime_type(image_path)
            
            # 构建提示词
            prompt = "请详细描述这张图片的内容，包括图片中的文字、图表、数据、结构等信息。如果图片包含表格，请提取表格数据。如果图片包含图表，请描述图表的类型、数据和趋势。"
            if context:
                prompt += f"\n上下文信息: {context}"
            
            # 构建消息
            messages = [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": prompt
                        },
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime_type};base64,{base64_image}"
                            }
                        }
                    ]
                }
            ]
            
            # 调用API
            api_base_lower = self.api_base.lower()
            is_full_url = "/chat/completions" in self.api_base
            
            # 检测API提供商
            no_bearer_providers = [
                "bigmodel.cn", "zhipu",  # 智谱AI
                "qianwen", "dashscope", "aliyun",  # 阿里云通义千问
            ]
            
            use_bearer = True
            for provider in no_bearer_providers:
                if provider in api_base_lower:
                    use_bearer = False
                    break
            
            auth_header = f"Bearer {self.api_key}" if use_bearer else self.api_key
            
            headers = {
                "Content-Type": "application/json",
                "Authorization": auth_header
            }
            
            # 构建URL（与主 LLM 客户端一致：按厂商补全 /v1 或 /v4）
            if is_full_url:
                url = self.api_base
            else:
                api_base_clean = self.api_base.rstrip('/')
                import re
                version_match = re.search(r'/v(\d+)', api_base_clean)
                if version_match:
                    url = f"{api_base_clean}/chat/completions"
                elif "bigmodel.cn" in api_base_lower or "zhipu" in api_base_lower:
                    url = f"{api_base_clean}/v4/chat/completions"
                elif "dashscope" in api_base_lower or "qianwen" in api_base_lower:
                    url = f"{api_base_clean}/v1/chat/completions"
                else:
                    url = f"{api_base_clean}/v1/chat/completions"
            
            data = {
                "model": self.model,
                "messages": messages,
                "max_tokens": 1000,
                "temperature": 0.3
            }
            
            for attempt in range(self.max_retries):
                try:
                    async with httpx.AsyncClient(timeout=self.timeout) as client:
                        response = await client.post(url, json=data, headers=headers)
                        response.raise_for_status()
                        result = response.json()
                    if not isinstance(result, dict) or "choices" not in result or not result["choices"]:
                        logger.warning(f"API响应格式异常: {result}")
                        return f"[图片: {Path(image_path).name}]"
                    msg = result["choices"][0].get("message")
                    content = msg.get("content") if isinstance(msg, dict) else None
                    if content:
                        logger.debug(f"成功处理图片: {Path(image_path).name}, 描述长度: {len(content)}")
                        return (content or "").strip() or f"[图片: {Path(image_path).name}]"
                    return f"[图片: {Path(image_path).name}]"
                except Exception as e:
                    logger.warning(f"视觉API调用失败 (尝试 {attempt + 1}/{self.max_retries}): {e}")
                    if attempt < self.max_retries - 1:
                        await asyncio.sleep(1 * (attempt + 1))
                    else:
                        logger.error(f"处理图片失败: {image_path}", exc_info=True)
                        return f"[图片: {Path(image_path).name} - 处理失败]"
                    
        except Exception as e:
            logger.error(f"处理图片失败: {image_path}", exc_info=True)
            return f"[图片: {Path(image_path).name} - 处理失败]"
    
    async def batch_describe_images(self, image_paths: list, context: Optional[str] = None) -> Dict[str, str]:
        """
        批量处理图片
        
        Args:
            image_paths: 图片文件路径列表
            context: 可选的上下文信息
            
        Returns:
            字典，键为图片路径，值为描述文本
        """
        results = {}
        for image_path in image_paths:
            description = await self.describe_image(image_path, context)
            results[image_path] = description
        return results

