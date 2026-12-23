"""Trip.com's anonymous, read-only endpoint uses the March 2025 MCP protocol."""

from core.mcp import HTTP_ERRORS, MAX_BYTES, Reader, failure, http
from .queries import TOOLS

PROTOCOL = "2025-03-26"
LOCAL_NOTE = "仅检查 Python 标准库的 HTTPS 支持，未验证 Trip.com 网络连接或服务状态"
available = Reader.available


def fetch_call(tool, arguments):
    reader = Reader("https://ext-agent-api.trip.com/mcp", TOOLS.values(),
                    protocol=PROTOCOL, max_bytes=MAX_BYTES)
    return reader.fetch_call(tool, arguments)
