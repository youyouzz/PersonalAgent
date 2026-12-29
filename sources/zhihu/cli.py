"""Resolve the official CLI installation without consulting PATH."""

import os
import sys


def binary():
    # Match the official run.sh layout. Never execute a namesake found on PATH.
    path = os.environ.get("PERSONAL_AGENT_ZHIHU_CLI")
    if path is None:
        home = os.environ.get("ZHIHU_CLI_HOME")
        if not home:
            if sys.platform == "darwin":
                base = os.path.expanduser("~/Library/Application Support")
            elif sys.platform == "linux":
                base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
            else:
                return None
            home = os.path.join(base, "zhihu-cli")
        path = os.path.join(home, "current", "zhihu-cli")
    if os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK):
        return path
    return None
