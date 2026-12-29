"""Bridge the host's multi-path note reads to the shared source interface."""

from core.adapters import StandardAdapter
from core.routing import capabilities
from . import xhs_source, xhs_tools
from .description import ACTIONS, DESCRIBE, PARTS, SCOPE, SCOPES, SEARCH_SORT, describe_params, path_parts
from .xhs_tools import check_parts


class Adapter(StandardAdapter):
    def __init__(self, name, module):
        super().__init__(name, module)
        self.blocked = xhs_source.BLOCK

    def plan(self, action, params, have, *, local=False):
        if action not in ACTIONS or not isinstance(params, dict) or set(params) - describe_params(action).keys():
            raise ValueError("小红书动作或参数无效")
        paths = [v for v in capabilities(have) if v in xhs_source.VIAS]
        if action == "search":
            params = {"sort": SEARCH_SORT, **params}
        elif "need" in params and not isinstance(params["need"], list):
            raise ValueError("need 须为非空数组")
        return dict(xhs_tools.route(action, paths, local=local, **params), source=self.name)

    def normalize(self, action, params, via, data, *, observed_at=None, exit_code=0):
        # Use the same action checks and defaults as plan, without authorizing any path.
        inputs = self.plan(action, params, [])["input"]
        if exit_code or not isinstance(data, dict):
            raise ValueError("请提供小红书读取材料及请求参数")
        if action == "read" and "need" in params:
            inputs["need"] = params["need"]
        if via is None:
            if set(data) - {"attempts", "error", "truncated"}:
                raise ValueError("多路径材料只接受尝试记录和读取状态")
            material = dict(data)
        else:
            if data.get("via", via) != via:
                raise ValueError("读取路径不一致")
            material = {"attempts": [dict(data, via=via)]}
        material.update(inputs, action=action)
        if observed_at is not None:
            material["observed_at"] = observed_at
        return xhs_source.normalize(material)

    def validate_result(self, raw):
        return xhs_source.validate_result(raw)
