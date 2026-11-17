from .spec import ToolSpec


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> ToolSpec:
        if spec.name in self._tools:
            raise ValueError(f"tool already registered: {spec.name}")
        if spec.schema.model_config.get("extra") != "forbid":
            raise ValueError(f"{spec.name}: schema must set model_config extra='forbid'")
        if not spec.scopes:
            raise ValueError(f"{spec.name}: a tool must declare at least one scope")
        self._tools[spec.name] = spec
        return spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)
