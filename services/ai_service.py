from abc import ABC, abstractmethod
from google.genai import Client as GeminiClient
from google.genai import types
from openai import AsyncOpenAI
import json
import re
import io
from PIL import Image
from config import config
from database.live_settings import chat_settings
from database.db_manager import db_manager


def _normalize_model_name(raw_name) -> str:
    if raw_name is None:
        return ""
    name = str(raw_name).strip()
    if "/models/" in name:
        return name.rsplit("/models/", 1)[1]
    if name.startswith("models/"):
        return name[len("models/"):]
    return name


def _unique_model_names(names) -> list:
    unique = []
    seen = set()
    for raw_name in names:
        name = _normalize_model_name(raw_name)
        if name and name not in seen:
            seen.add(name)
            unique.append(name)
    return unique



_QUIZ_PROMPT = """出一道随机的简体中文常识单选题，使用直接提问或反向排除题。
普通成年人可以立即回答。只有一个正确答案，另外三个为不同的错误答案。
题干不超过 120 个字，每个选项不超过 20 个字。仅返回 JSON 对象，格式如下：
{"question":"题干", "correct_answer":"答案", "incorrect_answers":["干扰项一", "干扰项二", "干扰项三"]}"""


class AIProvider(ABC):
    @abstractmethod
    async def generate_quiz(self) -> str:
        pass

    @abstractmethod
    async def analyze_message(self, text: str, image_bytes: bytes = None) -> dict:
        pass


    @abstractmethod
    async def generate_autoreply(self, user_message: str, knowledge_base_content: str) -> str:
        pass
        
    @abstractmethod
    async def get_models(self) -> list:
        pass

class GeminiProvider(AIProvider):
    def __init__(self, api_key: str, base_url: str = None):
        client_kwargs = {"api_key": api_key}
        base_url = (base_url or "").strip()
        if base_url:
            client_kwargs["http_options"] = types.HttpOptions(baseUrl=base_url)
        self.client = GeminiClient(**client_kwargs)
        self.api_key = api_key
        self.base_url = base_url or None
        
    async def _get_model_name(self, setting_key: str, default: str) -> str:
         async with db_manager.get_connection() as db:
            cursor = await db.execute("SELECT value FROM settings WHERE key = ?", (setting_key,))
            row = await cursor.fetchone()
            if row:
                return row[0]
            return default

    async def generate_quiz(self) -> str:
        model = await self._get_model_name('gemini_model_verification', 'gemini-2.5-flash-lite')
        response = await self.client.aio.models.generate_content(model=model, contents=_QUIZ_PROMPT)
        return response.text

    async def analyze_message(self, text: str, image_bytes: bytes = None) -> dict:
        model_name = await self._get_model_name('gemini_model_filter', 'gemini-2.5-flash')
        content = []
        prompt_parts = [
            "你是一个内容审查员。你的任务是分析提供给你的文本和/或图片内容，并判断其是否包含垃圾信息、恶意软件、钓鱼链接、不当言论、辱骂、攻击性词语或任何违反安全政策的内容。",
            "请严格按照要求，仅以JSON格式返回你的分析结果，不要包含任何额外的解释或标记。",
            "**输出格式**: 你必须且只能以严格的JSON格式返回你的分析结果，不得包含任何解释性文字或代码块标记。",
            "**JSON结构**:\n```json\n{\n  \"is_spam\": boolean,\n  \"reason\": \"string\"\n}\n```\n*   `is_spam`: 如果内容违反**任何一条**安全策略，则为 `true`；如果内容完全安全，则为 `false`。\n*   `reason`: 用一句话精准概括判断依据。如果违规，请明确指出违规的类型。如果安全，此字段固定为 `\"内容未发现违规。\"`",
            "\n--- 以下是需要分析的内容 ---",
        ]

        if text:
            content.append(text)
        
        if image_bytes:
            try:
                image = Image.open(io.BytesIO(image_bytes))
                content.append(image)
            except Exception as e:
                print(f"Error processing image for Gemini: {e}")

        if not content:
            return {"is_spam": False, "reason": "No content to analyze"}

        content.append("\n".join(prompt_parts))

        try:
            response = await self.client.aio.models.generate_content(
                model=model_name,
                contents=content
            )
            
            if not hasattr(response, 'candidates') or not response.candidates:
                return {"is_spam": True, "reason": "内容审查失败，可能包含不当内容。"}

            if response.candidates and response.candidates[0].content.parts:
                response_text = response.candidates[0].content.parts[0].text
            else:
                response_text = None
            
            if not response_text:
                raise ValueError("Gemini API returned an empty response.")
            
            clean_text = re.sub(r'```json\s*|\s*```', '', response_text).strip()
            result = json.loads(clean_text)
            return result
        except Exception as e:
            print(f"Gemini analysis failed: {e}")
            return {"is_spam": False, "reason": "Analysis failed"}


    async def generate_autoreply(self, user_message: str, knowledge_base_content: str) -> str:
        model_name = await self._get_model_name('gemini_model_autoreply', 'gemini-2.5-flash')
        if not knowledge_base_content or knowledge_base_content.strip() == "":
            return None

        prompt_parts = [
            "你是一个客服助手，必须严格根据提供的知识库内容来回答用户的问题。",
            "**重要规则：**",
            "1. 你只能根据知识库中的内容来回答用户的问题。",
            "2. 如果知识库中没有相关内容，你必须明确告诉用户：'抱歉，我无法根据现有知识库回答您的问题，请稍后管理员会为您回复。'",
            "3. 严禁编造、猜测或提供知识库中没有的信息。",
            "4. 如果用户的问题与知识库内容相关，请整理汇总相关知识库条目，用清晰、友好的语言回答。",
            "5. 回答要简洁明了，直接回答用户的问题。",
            "6. **重要：请使用Markdown格式回复**，可以使用以下Markdown语法：",
            "   - 使用 **粗体** 强调重要内容",
            "   - 使用 *斜体* 表示次要信息",
            "   - 使用 `代码` 格式表示技术术语或命令",
            "   - 使用列表格式（- 或 1.）组织内容",
            "   - 使用 > 引用块表示重要提示",
            "\n--- 知识库内容 ---",
            knowledge_base_content,
            "\n--- 用户问题 ---",
            user_message,
            "\n--- 请根据知识库内容回答用户问题（使用Markdown格式）---",
            "如果知识库中没有相关内容，请回复：'抱歉，我无法根据现有知识库回答您的问题，请稍后管理员会为您回复。'"
        ]

        try:
            response = await self.client.aio.models.generate_content(
                model=model_name,
                contents="\n".join(prompt_parts)
            )
            
            if not hasattr(response, 'candidates') or not response.candidates:
                return None

            if response.candidates and response.candidates[0].content.parts:
                response_text = response.candidates[0].content.parts[0].text
            else:
                response_text = None
            
            if not response_text:
                return None
            
            if "无法根据现有知识库" in response_text or "抱歉" in response_text:
                return None
            
            return response_text.strip()
        except Exception as e:
            print(f"Gemini自动回复生成失败: {e}")
            return None
    
    async def get_models(self) -> list:
        fetched_models = []
        try:
            async for model in await self.client.aio.models.list():
                fetched_models.append(
                    getattr(model, 'name', None) or getattr(model, 'id', None)
                )
        except Exception as e:
            print(f"Failed to fetch Gemini models: {e}")

        return _unique_model_names(fetched_models)


class OpenAIProvider(AIProvider):
    def __init__(self, api_key: str, base_url: str):
        self.client = AsyncOpenAI(api_key=api_key, base_url=base_url)

    async def _get_model_name(self, setting_key: str, default: str) -> str:
         async with db_manager.get_connection() as db:
            cursor = await db.execute("SELECT value FROM settings WHERE key = ?", (setting_key,))
            row = await cursor.fetchone()
            if row:
                return row[0]
            return default

    async def generate_quiz(self) -> str:
        model = await self._get_model_name('openai_model_verification', 'gpt-4.1-mini')
        response = await self.client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": _QUIZ_PROMPT}]
        )
        return response.choices[0].message.content

    async def analyze_message(self, text: str, image_bytes: bytes = None) -> dict:
        model_name = await self._get_model_name('openai_model_filter', 'gpt-4.1')
        messages = [
            {"role": "system", "content": "你是一个内容审查员。你的任务是分析提供给你的文本和/或图片内容，并判断其是否包含垃圾信息、恶意软件、钓鱼链接、不当言论、辱骂、攻击性词语或任何违反安全政策的内容。\n请严格按照要求，仅以JSON格式返回你的分析结果，不要包含任何额外的解释或标记。\n**输出格式**: 你必须且只能以严格的JSON格式返回你的分析结果，不得包含任何解释性文字或代码块标记。\n**JSON结构**:\n```json\n{\n  \"is_spam\": boolean,\n  \"reason\": \"string\"\n}\n```\n*   `is_spam`: 如果内容违反**任何一条**安全策略，则为 `true`；如果内容完全安全，则为 `false`。\n*   `reason`: 用一句话精准概括判断依据。如果违规，请明确指出违规的类型。如果安全，此字段固定为 `\"内容未发现违规。\"`"},
            {"role": "user", "content": []}
        ]

        if text:
             messages[1]["content"].append({"type": "text", "text": text})
        
        if image_bytes:
             import base64
             base64_image = base64.b64encode(image_bytes).decode('utf-8')
             messages[1]["content"].append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{base64_image}"
                }
            })

        if not messages[1]["content"]:
             return {"is_spam": False, "reason": "No content to analyze"}

        try:
            response = await self.client.chat.completions.create(
                model=model_name,
                messages=messages,
                response_format={ "type": "json_object" }
            )
            
            response_text = response.choices[0].message.content
            if not response_text:
                 raise ValueError("OpenAI API returned an empty response.")

            result = json.loads(response_text)
            return result
        except Exception as e:
            print(f"OpenAI analysis failed: {e}")
            return {"is_spam": False, "reason": "Analysis failed"}


    async def generate_autoreply(self, user_message: str, knowledge_base_content: str) -> str:
        model_name = await self._get_model_name('openai_model_autoreply', 'gpt-4.1')
        if not knowledge_base_content or knowledge_base_content.strip() == "":
            return None

        system_prompt = """你是一个客服助手，必须严格根据提供的知识库内容来回答用户的问题。
            **重要规则：**
            1. 你只能根据知识库中的内容来回答用户的问题。
            2. 如果知识库中没有相关内容，你必须明确告诉用户：'抱歉，我无法根据现有知识库回答您的问题，请稍后管理员会为您回复。'
            3. 严禁编造、猜测或提供知识库中没有的信息。
            4. 如果用户的问题与知识库内容相关，请整理汇总相关知识库条目，用清晰、友好的语言回答。
            5. 回答要简洁明了，直接回答用户的问题。
            6. **重要：请使用Markdown格式回复**，可以使用以下Markdown语法：
               - 使用 **粗体** 强调重要内容
               - 使用 *斜体* 表示次要信息
               - 使用 `代码` 格式表示技术术语或命令
               - 使用列表格式（- 或 1.）组织内容
               - 使用 > 引用块表示重要提示
        """

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "system", "content": f"--- 知识库内容 ---\n{knowledge_base_content}"},
            {"role": "user", "content": user_message}
        ]

        try:
            response = await self.client.chat.completions.create(
                model=model_name,
                messages=messages
            )
            response_text = response.choices[0].message.content
            
            if not response_text:
                return None
            
            if "无法根据现有知识库" in response_text or "抱歉" in response_text:
                return None
            
            return response_text.strip()
        except Exception as e:
             print(f"OpenAI autoreply failed: {e}")
             return None
    
    async def get_models(self) -> list:
        fetched_models = []
        try:
            models = await self.client.models.list()
            fetched_models = [
                getattr(model, 'id', None) or getattr(model, 'name', None)
                for model in getattr(models, 'data', [])
            ]
        except Exception as e:
            print(f"Failed to list models: {e}")

        return _unique_model_names(fetched_models)


class AIService:
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(AIService, cls).__new__(cls)
            cls._instance.provider = None
        return cls._instance

    async def get_provider(self) -> AIProvider:
        async with db_manager.get_connection() as db:
            cursor = await db.execute("SELECT value FROM settings WHERE key = 'ai_provider'")
            row = await cursor.fetchone()
            provider_type = row[0] if row else 'gemini'
        
        if provider_type == 'gemini':
            if not config.GEMINI_API_KEY:
                return None
            return GeminiProvider(config.GEMINI_API_KEY, config.GEMINI_BASE_URL)
        elif provider_type == 'openai':
            if not config.OPENAI_API_KEY:
                return None
            return OpenAIProvider(config.OPENAI_API_KEY, config.OPENAI_BASE_URL)
        return None

    async def analyze_message(self, message, image_bytes: bytes = None) -> dict:
        if not chat_settings.current.ai_enabled:
             return {"is_spam": False, "reason": "AI filter disabled"}
        
        provider = await self.get_provider()
        if not provider:
             return {"is_spam": False, "reason": "No AI provider configured"}
        
        text = message.text or message.caption or ""
        return await provider.analyze_message(text, image_bytes)


    async def generate_autoreply(self, user_message: str, knowledge_base_content: str) -> str:
        provider = await self.get_provider()
        if not provider:
            return None
        return await provider.generate_autoreply(user_message, knowledge_base_content)

    async def get_available_models(self, provider_type: str) -> list:
        if provider_type == 'gemini':
            if not config.GEMINI_API_KEY: return []
            return await GeminiProvider(config.GEMINI_API_KEY, config.GEMINI_BASE_URL).get_models()
        elif provider_type == 'openai':
             if not config.OPENAI_API_KEY: return []
             return await OpenAIProvider(config.OPENAI_API_KEY, config.OPENAI_BASE_URL).get_models()
        return []

ai_service = AIService()
