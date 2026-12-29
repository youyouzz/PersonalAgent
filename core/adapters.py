"""Load only registered sources. Keep platform-specific response formats in their adapters."""

from functools import lru_cache
from importlib import import_module
from types import ModuleType
from typing import AbstractSet, Optional, Protocol, Tuple, runtime_checkable

from core.catalog import citation_sources, is_standard_source, read_catalog, validate_entry
from core.errors import BLOCK

_CATALOG = read_catalog()
ALL_SOURCES = tuple(_CATALOG["sources"])
SOURCES = tuple(name for name, spec in _CATALOG["sources"].items() if is_standard_source(spec))
SELF_ROUTED = tuple(s for s in ALL_SOURCES if s not in SOURCES)


@runtime_checkable
class SourceAdapter(Protocol):
    """The host authorizes paths. Adapters plan, interpret and recheck evidence offline."""
    name: str
    module: ModuleType
    actions: Tuple[str, ...]
    blocked: AbstractSet[str]

    def describe(self, action: str) -> dict: ...
    def plan(self, action: str, params: dict, have: list, *, local: bool = False) -> dict: ...
    def normalize(self, action: str, params: dict, via: Optional[str], data: object, *,
                  observed_at: Optional[str] = None, exit_code: int = 0) -> dict: ...
    def validate_result(self, raw: dict) -> dict: ...


class StandardAdapter:
    """Default implementation for modules exposing routes and parse."""

    def __init__(self, name, module):
        self.name = name
        self.module = module
        self.actions = tuple(module.ACTIONS)
        self.blocked = BLOCK

    def describe(self, action):
        from core.describe import describe
        return describe(self.name, action)

    def plan(self, action, params, have, *, local=False):
        from core.routing import plan
        return plan(self.name, action, params, have, local=local)

    def normalize(self, action, params, via, data, *, observed_at=None, exit_code=0):
        from core.receipts import normalize
        return normalize(self.name, action, params, via, data, observed_at=observed_at, exit_code=exit_code)

    def validate_result(self, raw):
        from core.receipts import validate_result
        if raw.get("source") != self.name:
            raise ValueError("回执与所选来源不一致")
        return validate_result(raw)


@lru_cache(maxsize=None)
def get_adapter(source: str) -> SourceAdapter:
    if source not in ALL_SOURCES:
        raise ValueError("未登记的平台")
    validate_entry(_CATALOG, "sources", source)
    try:
        module = import_module(f"sources.{source}.adapter")
        if bool(_CATALOG["sources"][source].get("citation_domains")) != callable(getattr(module, "citation_url", None)):
            raise ValueError(f"{source} 的引用域名和 citation_url 必须同时声明")
        if source in SELF_ROUTED:
            implementation = module.Adapter(source, module)
        else:
            if not all(callable(getattr(module, name, None)) for name in ("routes", "parse")):
                raise ValueError(f"{source} 缺少 routes 或 parse")
            implementation = StandardAdapter(source, module)
        if (not isinstance(implementation, SourceAdapter) or not implementation.actions
                or not all(isinstance(a, str) and a for a in implementation.actions)
                or len(set(implementation.actions)) != len(implementation.actions)
                or set(module.DESCRIBE["example"]) != set(implementation.actions)):
            raise ValueError(f"{source} 的动作或说明不符合适配器接口")
        return implementation
    except (ImportError, AttributeError, KeyError, TypeError, SyntaxError) as exc:
        raise ValueError(f"无法加载 {source} 的适配器") from exc


def adapter(source):
    """Platform-specific helpers, e.g. canonical product links and identifier parsers."""
    return get_adapter(source).module


def citation_adapter(host):
    """Select the most specific registered domain, without importing unrelated adapters."""
    domains = citation_sources(_CATALOG, host=host)
    return adapter(domains[max(domains, key=len)]) if domains else None
