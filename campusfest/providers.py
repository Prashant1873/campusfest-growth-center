import json
import os
from dataclasses import dataclass, field
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

from google import genai
from google.genai import errors, types

OLLAMA_URL = "http://127.0.0.1:11434"
LOCAL_MODEL = "qwen3:1.7b"


class ProviderError(RuntimeError):
    pass


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]
    id: str | None = None


@dataclass
class Message:
    role: str
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    call: ToolCall | None = None
    result: dict | None = None
    native: Any = None


class GeminiProvider:
    name = "Gemini"

    def __init__(self, key: str, model: str):
        self.model = model
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(
            timeout=20_000, retry_options=types.HttpRetryOptions(attempts=1),
        ))

    def complete(self, instruction: str, messages: list[Message], tools: list[dict]) -> Message:
        contents = []
        tool_parts = []
        for message in messages:
            if message.role == "tool":
                tool_parts.append(types.Part(function_response=types.FunctionResponse(
                    name=message.call.name, response=message.result, id=message.call.id,
                )))
                continue
            if tool_parts:
                contents.append(types.Content(role="tool", parts=tool_parts))
                tool_parts = []
            contents.append(message.native or types.Content(
                role="model" if message.role == "assistant" else "user",
                parts=[types.Part.from_text(text=message.text)],
            ))
        if tool_parts:
            contents.append(types.Content(role="tool", parts=tool_parts))
        declarations = [types.FunctionDeclaration(name=tool["name"], description=tool["description"],
                                                   parameters_json_schema=tool["parameters"]) for tool in tools]
        try:
            response = self.client.models.generate_content(
                model=self.model, contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=instruction,
                    tools=[types.Tool(function_declarations=declarations)] if declarations else None,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                    max_output_tokens=900, temperature=0.2,
                ),
            )
        except (errors.APIError, OSError, TimeoutError) as error:
            raise ProviderError("Gemini could not answer. Check the configured model, API access, or quota.") from error
        content = response.candidates[0].content if response.candidates else None
        if not content:
            raise ProviderError("Gemini returned no response. Try rephrasing the question.")
        calls = [ToolCall(part.function_call.name or "", part.function_call.args or {}, part.function_call.id)
                 for part in content.parts or [] if part.function_call]
        text = "\n".join(part.text for part in content.parts or [] if part.text and not part.thought)
        return Message("assistant", text, calls, native=content)


class OllamaProvider:
    name = "Local model"

    def __init__(self, model: str):
        self.model = model

    def generate(self, history: list[dict], tools: list[dict], *, response_format: dict | None = None) -> dict:
        payload = {"model": self.model, "messages": history,
                   "tools": [{"type": "function", "function": tool} for tool in tools],
                   "stream": False, "think": False,
                   "options": {"temperature": 0.15, "num_ctx": 4096, "num_predict": 270}}
        if response_format:
            payload["format"] = response_format
        request = Request(OLLAMA_URL + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=65) as response:
                return json.load(response)["message"]
        except (URLError, TimeoutError, ValueError, KeyError) as error:
            raise ProviderError("The local model did not respond. Check that Ollama is running and the model is installed.") from error

    def complete(self, instruction: str, messages: list[Message], tools: list[dict]) -> Message:
        history = [{"role": "system", "content": instruction}]
        for message in messages:
            if message.native:
                history.append(message.native)
            elif message.role == "tool":
                history.append({"role": "tool", "tool_name": message.call.name,
                                "content": json.dumps(message.result, separators=(",", ":"), ensure_ascii=False)})
            else:
                history.append({"role": message.role, "content": message.text})
        message = self.generate(history, tools)
        calls = [ToolCall(item["function"]["name"], item["function"].get("arguments", {}))
                 for item in message.get("tool_calls", [])]
        return Message("assistant", message.get("content", ""), calls, native=message)

    def propose_task(self, question: str, campaign: str, prior_context: str) -> dict:
        schema = {"type": "object", "properties": {
            "title": {"type": "string"}, "notes": {"type": "string"}, "owner": {"type": "string"},
            "due_date": {"type": "string"},
        }, "required": ["title", "notes"]}
        history = [{"role": "system", "content": (
            "Write one actionable campaign task as JSON. Use the requested title if supplied. "
            "Use a short title and actionable notes. Include owner and ISO due date only if explicitly specified."
        )}, {"role": "user", "content": f"Campaign: {campaign}\nContext: {prior_context[:700]}\nRequest: {question}"}]
        response = self.generate(history, [], response_format=schema)
        try:
            result = json.loads(response.get("content", ""))
        except ValueError as error:
            raise ProviderError("The model could not draft that task. Try stating the campaign and action explicitly.") from error
        if not isinstance(result, dict):
            raise ProviderError("The model did not return a task proposal.")
        return dict(result, campaign=campaign)


def configured_provider():
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if key:
        return GeminiProvider(key, os.environ.get("GEMINI_MODEL", "gemini-3.8-flash"))
    requested = os.environ.get("OLLAMA_MODEL")
    if requested:
        return OllamaProvider(requested)
    try:
        with urlopen(OLLAMA_URL + "/api/tags", timeout=1) as response:
            models = json.load(response).get("models", [])
    except (URLError, TimeoutError, ValueError):
        return None
    return OllamaProvider(LOCAL_MODEL) if any(model.get("name") == LOCAL_MODEL for model in models) else None
