"""Scripted model so plugin experiments need no API key."""

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types


class FakeLlm(BaseLlm):
    model: str = "fake"

    async def generate_content_async(self, llm_request, stream=False):
        last = llm_request.contents[-1] if llm_request.contents else None
        has_result = last and any(p.function_response for p in last.parts or [])
        if has_result:
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="done")]))
            return
        yield LlmResponse(
            content=types.Content(
                role="model",
                parts=[
                    types.Part(function_call=types.FunctionCall(name="echo", args={"text": "hi"})),
                    types.Part(function_call=types.FunctionCall(name="blocked", args={})),
                ],
            )
        )
