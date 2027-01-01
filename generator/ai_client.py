"""Chat client shared by the planner, code generator and debugger."""

import json
import os
import re
from typing import Optional
from urllib.parse import urlsplit

import httpx
from openai import APIError, APIStatusError, OpenAI


def _connection(provider: str, together_key: Optional[str]):
    base = os.getenv("MANIMBOT_BASE_URL", "").strip().rstrip("/")
    if provider in ("openai", "together") and base:
        raise ValueError("Set MANIMBOT_PROVIDER=compatible for a custom MANIMBOT_BASE_URL")

    local = False
    if provider == "together":
        base, variable = "https://api.together.ai/v1", "TOGETHER_API_KEY"
    elif provider == "openai":
        base, variable = "https://api.openai.com/v1", "OPENAI_API_KEY"
        if os.getenv("OPENAI_BASE_URL", base).rstrip("/") != base:
            raise ValueError("Use MANIMBOT_PROVIDER=compatible for a custom OpenAI endpoint")
    elif provider in ("compatible", "azure"):
        url = urlsplit(base)
        local = url.hostname in ("localhost", "127.0.0.1", "::1")
        if (not url.hostname or url.username is not None or url.query or url.fragment
                or not (url.scheme == "https" or (local and url.scheme == "http"))):
            raise ValueError("MANIMBOT_BASE_URL requires HTTPS or a local HTTP server")
        if provider == "azure":
            if not url.hostname.endswith(".openai.azure.com") or url.path != "/openai/v1":
                raise ValueError("Expected an Azure OpenAI resource URL ending in /openai/v1")
            variable = "AZURE_OPENAI_API_KEY"
        else:
            variable = "MANIMBOT_API_KEY"
    else:
        raise ValueError("Unknown MANIMBOT_PROVIDER")

    key = together_key or os.getenv(variable, "").strip()
    if not key and not local:
        raise ValueError(f"Set {variable} for the selected provider")
    return base, key or "local", local


TOGETHER_MODEL = "moonshotai/Kimi-K3"


def _json_mode_rejected(exc: APIStatusError) -> bool:
    if exc.status_code not in (400, 422):
        return False
    if exc.param == "response_format":
        return True
    body = exc.body if isinstance(exc.body, dict) else {}
    detail = body.get("detail")
    if isinstance(detail, list):
        return any(isinstance(item, dict) and item.get("loc") in
                   (["body", "response_format"], ["response_format"]) for item in detail)
    message = str(body.get("message") or detail or "").lower()
    return bool(re.search(r"response[_ -]format|json[_ -](mode|object)", message)
                and re.search(r"unsupported|not support|not (allowed|permitted)|unknown|unrecognized", message))


class LLMClient:
    def __init__(self, *, together_key: Optional[str] = None):
        # Keep existing Together installations on the same route, even if an
        # unrelated tool has exported an OpenAI key in the same shell.
        default = "together" if os.getenv("TOGETHER_API_KEY") else "openai"
        provider = "together" if together_key else os.getenv("MANIMBOT_PROVIDER", default)
        base, key, local = _connection(provider, together_key)
        self.provider = provider
        defaults = {"together": TOGETHER_MODEL, "openai": "gpt-4.1"}
        self.model = os.getenv("MANIMBOT_MODEL", defaults.get(provider, "")).strip()
        if not self.model:
            raise ValueError("Set MANIMBOT_MODEL to the model or deployment ID")
        try:
            self.temperature = float(os.getenv("MANIMBOT_TEMPERATURE", "0.7"))
            self.max_tokens = int(os.getenv("MANIMBOT_MAX_TOKENS", "0"))
        except ValueError:
            raise ValueError("Check MANIMBOT_TEMPERATURE and MANIMBOT_MAX_TOKENS") from None
        if not 0 <= self.temperature <= 2 or self.max_tokens < 0:
            raise ValueError("Expected temperature in [0, 2] and a non-negative token limit")
        self.client = OpenAI(
            api_key=key, base_url=base, max_retries=0,
            http_client=httpx.Client(follow_redirects=False, trust_env=not local),
        )
        if provider != "openai":
            self.client.organization = None
            self.client.project = None

    def _complete(self, messages: list, max_tokens: int, *,
                  structured: bool = False, retry_code: bool = False) -> str:
        options = dict(
            model=self.model, messages=messages, temperature=self.temperature,
            top_p=0.9, max_tokens=self.max_tokens or max_tokens,
        )
        if self.provider == "together" and self.model == TOGETHER_MODEL:
            # Leave the output budget for the plan or code, not hidden reasoning.
            options["extra_body"] = {"reasoning": {"enabled": False}}
        if structured:
            options["response_format"] = {"type": "json_object"}
        client = self.client
        if retry_code:
            client = client.with_options(max_retries=2)
            if self.provider != "openai":
                # A copied SDK client can read OpenAI settings from the environment again.
                client.organization = None
                client.project = None
        try:
            response = client.chat.completions.create(**options)
        except APIStatusError as exc:
            if structured and _json_mode_rejected(exc):
                return self._complete(messages, max_tokens)
            code = str(exc.code or "")
            suffix = ""
            if code != client.api_key and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", code):
                suffix = f", {code}"
            model = self.model if re.fullmatch(r"[a-zA-Z0-9_./:-]{1,160}", self.model) else "configured model"
            raise RuntimeError(f"Chat request failed for {model} (HTTP {exc.status_code}{suffix})") from None
        except APIError:
            raise RuntimeError("Chat request failed. Check the model server.") from None
        content = response.choices[0].message.content if response.choices else None
        if not content or not content.strip():
            raise RuntimeError("The model returned no text")
        return content

    def generate_code(self, messages: list, max_tokens: int = 8000) -> str:
        return self._complete(messages, max_tokens, retry_code=True)

    def generate_json(self, messages: list, max_tokens: int = 2000) -> str:
        content = self._complete(messages, max_tokens, structured=True)
        try:
            return self._extract_json_text(content)
        except json.JSONDecodeError:
            raise RuntimeError("The model did not return valid JSON") from None

    def _extract_json_text(self, raw: str) -> str:
        """Strip thinking tags and markdown fences, return the JSON string."""
        text = raw.strip()
        text = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL).strip()
        text = re.sub(r'```(?:json)?\s*', '', text).strip()
        # Validate it's actually JSON
        json.loads(text)
        return text

    def generate_manim_scene(self, user_request: str, context_messages: list = None) -> str:
        """
        Generate a Manim scene based on user request
        
        Args:
            user_request: Description of what the user wants to animate
            context_messages: Optional list of context messages (examples, descriptions)
            
        Returns:
            Generated Python code for a Manim scene
        """
        messages = []
        
        # Add system message
        messages.append({
            "role": "system",
            "content": """You are an expert Manim animation developer specializing in creating educational videos.

Your task is to generate a complete, executable Manim Python script that explains a concept visually.

CRITICAL REQUIREMENTS:
1. Output ONLY valid Python code - no markdown, no triple backticks, no explanations outside the code
2. The code must be immediately executable as-is
3. Create ONE Scene class that inherits from Scene
4. Include comprehensive text explanations WITHIN the animation itself using Text objects
5. Use clear, step-by-step animations that build understanding

TEXT IN ANIMATION:
- Add title text explaining what is being demonstrated
- Include step-by-step explanations as objects are animated
- Use the Write animation to introduce text gradually
- Add concluding text that summarizes the concept
- Make text large enough to read clearly (font_size >= 36)

CODE STRUCTURE:
- Start with: from manim import *
- Include all necessary imports at the top
- Create one Scene class with a construct() method
- Use meaningful variable names
- Add comments explaining key sections
- Use self.play() and self.wait() for timing
- Include self.add() calls for layering objects

ANIMATION BEST PRACTICES:
- Start with a title and context
- Build complexity gradually
- Show intermediate steps, not just final results
- Use colors to highlight important concepts
- Coordinate text and visual animations timing
- End with a summary of what was learned

Generate the complete working code now."""
        })
        
        # Add context messages if provided
        if context_messages:
            messages.extend(context_messages)
        
        # Add user request
        messages.append({
            "role": "user",
            "content": f"""Create a Manim educational animation that explains: {user_request}

Include:
- A clear title at the start
- Step-by-step visual explanation with accompanying text
- Key concepts highlighted with animations and text
- A concluding summary
- All text explanations should be IN the animation using Text objects

Remember: Output ONLY the executable Python code, starting with imports and ending with the Scene class."""
        })
        
        return self.generate_code(messages)
    
    def debug_and_fix_code(self, user_request: str, broken_code: str, error_message: str) -> str:
        """
        Debug and fix broken Manim code by feeding error back to the LLM
        
        Args:
            user_request: Original description of animation
            broken_code: The code that failed to render
            error_message: Error message from the rendering failure
            
        Returns:
            Fixed Python code for a Manim scene
        """
        messages = []
        
        # Add system message for debugging
        messages.append({
            "role": "system",
            "content": """You are an expert Manim animator debugging broken code.

A previous attempt to generate Manim code failed during rendering.
You must analyze the error and generate FIXED code that will work.

CRITICAL REQUIREMENTS:
1. Output ONLY valid Python code - no markdown, no explanations
2. The code must be immediately executable
3. Avoid constructs that cause rendering issues:
   - Do NOT use NumberLine with include_numbers=True
   - Do NOT use DecimalNumber for simple labels
   - Use Text() for simple text labels instead
   - Do NOT use complex Tex() expressions with special characters
4. Simplify the animation logic while keeping the core concept
5. Test your assumptions about available Manim objects
6. Use Text objects instead of complex LaTeX rendering

Remember: The error indicates what went wrong. Fix the specific issue while maintaining the educational intent."""
        })
        
        # Add context with broken code and error
        messages.append({
            "role": "user",
            "content": f"""The previous attempt to generate a Manim scene for '{user_request}' failed.

BROKEN CODE:
```python
{broken_code}
```

ERROR MESSAGE:
```
{error_message[:1000]}
```

Please fix this code. The error tells you what's wrong. Generate corrected code that:
1. Avoids the error that occurred
2. Still demonstrates the concept: {user_request}
3. Uses simpler, more reliable Manim patterns
4. Works immediately without rendering issues

Output ONLY the corrected Python code."""
        })
        
        return self.generate_code(messages)


class TogetherAIClient(LLMClient):
    """Retain the original constructor for callers supplying a Together key."""

    def __init__(self, api_key: Optional[str] = None):
        key = api_key or os.getenv("TOGETHER_API_KEY")
        if not key:
            raise ValueError("TOGETHER_API_KEY environment variable not set")
        super().__init__(together_key=key)
        self.api_key = key
