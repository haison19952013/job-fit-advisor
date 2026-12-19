"""A check in code that the Research agent really ran both searches.

The prompt tells it to use both Google (a Gemini sub-agent) and Tavily, but a prompt is only a
request: the model may skip one. The Advisor calls this when the researcher hands back its answer.
It reads the chat's events, so it relies on what the harness saw, not on what the model says.

- A search that was never called: the snapshot is refused (`research_incomplete`).
- A search that was called but only returned errors (no key, service down): the snapshot stands,
  but the Advisor is told which search failed, so the reader hears that it rests on one search.
"""

REQUIRED_SEARCHES = ("google_search_agent", "web_search")


def required_searches(google: bool) -> tuple[str, ...]:
    """Google search is optional (`google_search_enabled`); Tavily is always required."""
    return REQUIRED_SEARCHES if google else ("web_search",)


def own_site_searched(events, invocation_id: str) -> bool:
    """True when the researcher ran `web_search` limited to one site (`site` set), i.e. it looked at
    the company's own website first. Not required (a small company may have none); the Advisor
    is told when it did not, so the reader knows the facts come from third parties only."""
    for ev in events:
        if ev.invocation_id != invocation_id or ev.author != "researcher":
            continue
        for call in ev.get_function_calls():
            if call.name == "web_search" and (call.args or {}).get("site"):
                return True
    return False


def search_report(events, invocation_id: str, google: bool = True) -> tuple[list[str], list[str]]:
    """`(missing, failed)` among the required searches, from this turn's events: `missing` were
    never called by the researcher, `failed` were called but every answer was an error."""
    required = required_searches(google)
    called: set[str] = set()
    worked: set[str] = set()
    for ev in events:
        if ev.invocation_id != invocation_id or ev.author != "researcher":
            continue
        called |= {call.name for call in ev.get_function_calls()}
        for reply in ev.get_function_responses():
            answer = reply.response
            if not (isinstance(answer, dict) and "error" in answer):
                worked.add(reply.name)
    missing = [name for name in required if name not in called]
    failed = [name for name in required if name in called and name not in worked]
    return missing, failed
