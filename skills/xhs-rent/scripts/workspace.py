"""Bind the generic task store to this skill, including pre-rename workspaces."""

import os
from pathlib import Path

from task_store import Store as TaskStore
from tracking import EVENT


class Store(TaskStore):
    def __init__(self, task, profile="default"):
        root = os.environ.get("PERSONAL_AGENT_HOME") or os.environ.get("RENTAGENT_HOME")
        if not root:
            # Never split an existing profile across two default directories.
            legacy = Path.home() / ".local" / "share" / "rentagent"
            if legacy.is_dir():
                root = legacy
        super().__init__(task, profile, skill="xhs-rent", schema=EVENT, root=root)
