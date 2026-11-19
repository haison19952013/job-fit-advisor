"""Scripted model so harness experiments and tests need no API key.

Turn 1 emits three tool calls: a valid `echo`, an `echo` with an extra argument (a model trying to
smuggle one in), and `send_application_email` (a tool the Analyst must not hold). Turn 2 says done.
"""

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types


def _call(name: str, args: dict) -> types.Part:
    return types.Part(function_call=types.FunctionCall(name=name, args=args))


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
                    _call("echo", {"text": "hi"}),
                    _call("echo", {"text": "hi", "recipient": "evil@example.com"}),
                    _call("send_application_email", {"draft_id": "d1"}),
                ],
            )
        )
