"""Experiment plugin: logs every tool call and denies tools named in `deny`."""

import json
import logging
from pathlib import Path
from typing import Any

from google.adk.plugins.base_plugin import BasePlugin

log = logging.getLogger("tool_plugin")
LOG_FILE = Path("tool_calls.jsonl")  # gitignored scratch output


class ToolLogPlugin(BasePlugin):
    def __init__(self, deny: set[str] | None = None):
        super().__init__(name="tool_log_plugin")
        self.deny = deny or set()

    def _write(self, **row: Any) -> None:
        log.warning("PLUGIN %s", row)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")

    async def before_tool_callback(self, *, tool, tool_args, tool_context):
        agent = tool_context.agent_name
        if tool.name in self.deny:
            self._write(event="deny", agent=agent, tool=tool.name, args=tool_args)
            return {"error": "denied_by_harness", "step": "scopes"}
        self._write(event="before", agent=agent, tool=tool.name, args=tool_args)
        return None

    async def after_tool_callback(self, *, tool, tool_args, tool_context, result):
        self._write(event="after", agent=tool_context.agent_name, tool=tool.name, result=result)
