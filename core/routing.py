"""Assign requested parts of a read to permitted, independent tool paths."""


def select_paths(need, available, preference, groups, *, only=None, failed=(), allow_fallback=True):
    """Return (path, parts, backup) groups and parts that cannot be read.

    Callers handle platform errors and timeouts before invoking this function. Two
    tools backed by one provider cannot serve as each other's fallback.
    """
    excluded = {groups[via] for via in failed}
    usable = {v for v in available if groups[v] not in excluded and only in (None, v)}
    chosen, unavailable = {}, []
    for part in need:
        via = next((v for v in preference[part] if v in usable), None)
        if via is None:
            unavailable.append(part)
        else:
            chosen.setdefault(via, []).append(part)

    paths = []
    for via, parts in chosen.items():
        backup = None
        if allow_fallback and only is None:
            backup = next((v for v in preference[parts[0]]
                           if v in usable and groups[v] != groups[via]
                           and all(v in preference[part] for part in parts)), None)
        paths.append((via, parts, backup))
    return paths, unavailable


def routes(source, action, params):
    from core.adapters import SOURCES, adapter
    if source not in SOURCES:
        raise ValueError("该平台请使用自己的调用计划")
    module = adapter(source)
    if action not in module.ACTIONS or not isinstance(params, dict):
        raise ValueError("该平台不支持这个动作")
    for k in ("query", "target", "city"):
        value = params.get(k)
        if value is not None and (not isinstance(value, str) or not value.isprintable()
                                  or value.lstrip().startswith("-")):
            raise ValueError("请提供合法的关键词、城市或读取目标")
    return module.routes(action, params)


def capabilities(values):
    return list(dict.fromkeys(v.strip() for entry in values for v in entry.split(",") if v.strip()))


def plan(source, action, params, have, *, local=False):
    """Keep the routes the host declared. Optionally drop paths this machine certainly lacks.

    With local=True every declared path is checked against local files only (no tool runs, no
    network, no login). A path is dropped only when the check says False. Unknown stays. The
    reasons go in a top-level `preflight` list, never into the steps, so check-call still
    matches each step exactly.
    """
    from core.preflight import local_check
    have = capabilities(have)
    steps = [s for s in routes(source, action, params) if s["via"] in have]
    if not local:
        return {"source": source, "action": action, "steps": steps,
                "unavailable": None if steps else "NO_ROUTE"}
    kept, checks = [], []
    for step in steps:
        check = local_check(source, action, step["via"], argv=step.get("argv"))
        if check not in checks:
            checks.append(check)
        if check["local"] is not False:
            kept.append(step)
    return {"source": source, "action": action, "steps": kept,
            "unavailable": None if kept else "NO_ROUTE", "access_checked": False,
            "preflight": checks}
