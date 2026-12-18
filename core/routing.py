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
