"""Offline HTTP/SSE checks for the anonymous MCP readers."""

import io
import json
import ssl
import unittest
from unittest.mock import Mock, patch

from core import mcp


def message(idx, result):
    return json.dumps({"jsonrpc": "2.0", "id": idx, "result": result}).encode()


def response(body=b"", *, status=200, session=None, stream=False):
    reply = io.BytesIO(body)
    reply.status = status
    mime = "text/event-stream; charset=utf-8" if stream else "application/json"
    reply.getheader = {"Mcp-Session-Id": session, "Content-Type": mime}.get
    reply.isclosed = lambda: reply.tell() == len(body)
    return reply


def handshake():
    return [response(message(1, {"protocolVersion": mcp.PROTOCOL})), response(status=202)]


class SearchMCPTest(unittest.TestCase):
    def setUp(self):
        h = patch.object(mcp.http.client, "HTTPSConnection")
        self.https = h.start()
        self.addCleanup(h.stop)
        self.conn = self.https.return_value
        self.reader = mcp.Reader("https://search.example.org/mcp/", {"search"},
                                 headers={"User-Agent": "mcp/1.0.0"})

    def search(self):
        return self.reader.fetch_call("search", {"query": "test"})

    def test_mixed_json_and_event_stream_with_scoped_session(self):
        payload = {"content": [{"type": "text", "text": "查询结果"}]}
        body = (b": heartbeat\r\n\r\ndata: \n\n"
                b'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n'
                b"event: message\r\ndata: " + message(2, payload).replace(b', "result":', b',\r\ndata: "result":')
                + b"\r\n\r\ndata: ignored\n\n")
        self.conn.getresponse.side_effect = [
            response(b'data: ' + message(1, {"protocolVersion": mcp.PROTOCOL}) + b'\n\n',
                     stream=True, session="s1"),
            response(status=204), response(body, stream=True),
            *handshake(), response(message(2, payload))]
        for _ in range(2):
            self.assertEqual(self.search(), payload)
        calls = self.conn.request.call_args_list
        self.assertEqual(len(calls), 6)
        self.https.assert_called_with("search.example.org", timeout=20)
        for i, call in enumerate(calls):
            self.assertEqual(call.args, ("POST", "/mcp/"))
            h = call.kwargs["headers"]
            self.assertEqual(h["MCP-Protocol-Version"], "2025-06-18")
            self.assertEqual(h["User-Agent"], "mcp/1.0.0")
            self.assertEqual(h.get("Mcp-Session-Id"), "s1" if i in (1, 2) else None)
        self.assertEqual(json.loads(calls[2].kwargs["body"])["params"],
                         {"name": "search", "arguments": {"query": "test"}})

    def test_stream_is_bounded_and_id_checked(self):
        self.reader.max_bytes = 256
        for data in [b": ping\n" * 40 + b"data: " + message(2, {}) + b"\n\n",
                     b"data: " + b"x" * 260, b": ping\n",
                     b"data: " + message(22, {}) + b"\n\n", b"data: {}\n\n"]:
            self.conn.getresponse.side_effect = [*handshake(), response(data, stream=True)]
            self.assertEqual(self.search(), {"error": "TOOL_ERROR"})
        with patch.object(mcp.time, "monotonic", side_effect=[0, 1, 50]):
            self.conn.getresponse.side_effect = [*handshake(), response(b": ping\n\n", stream=True)]
            self.assertEqual(self.search(), {"error": "TIMEOUT"})

    def test_invalid_session_and_malformed_json_never_leak_response_details(self):
        init = message(1, {"protocolVersion": mcp.PROTOCOL})
        self.conn.getresponse.side_effect = [response(init, session="bad\r\nX-Header: PRIVATE")]
        self.assertEqual(self.search(), {"error": "TOOL_ERROR"})
        self.conn.request.assert_called_once()
        self.reader.max_bytes = 256
        for raw in (b"PRIVATE", b"x" * 257, message(1, {}),
                    b'{"jsonrpc":"2.0","id":2,"error":{"code":500,"message":"PRIVATE"}}'):
            self.conn.getresponse.side_effect = [*handshake(), response(raw)]
            self.assertEqual(self.search(), {"error": "TOOL_ERROR"})

    def test_allowlist_no_credentials_and_no_http_redirect(self):
        for url in ("http://example.org/mcp", "https://test@example.org/mcp",
                    "https://example.org/mcp?key=secret", "https://example.org/mcp#secret"):
            with self.assertRaises(ValueError):
                mcp.Reader(url, {"search"})
        for headers in ({"Authorization": "private"}, {"cookie": "private"}, {"User-Agent": "x\ny"}):
            with self.assertRaises(ValueError):
                mcp.Reader("https://example.org/mcp", {"search"}, headers=headers)
        with self.assertRaises(ValueError):
            self.reader.fetch_call("publish", {})
        self.https.assert_not_called()
        for status, code in [(301, "TOOL_ERROR"), (402, "QUOTA_EXCEEDED"), (429, "RATE_LIMITED")]:
            self.conn.reset_mock()
            self.conn.getresponse.side_effect = [response(status=status)]
            self.assertEqual(self.search(), {"error": code})
            self.conn.request.assert_called_once()

    def test_only_retry_a_handshake_before_sending_any_request(self):
        self.conn.sock = None
        self.conn.connect.side_effect = [ssl.SSLEOFError(), None, None, None]
        self.conn.getresponse.side_effect = [*handshake(), ssl.SSLEOFError()]
        self.assertEqual(self.search(), {"error": "TOOL_ERROR"})
        self.assertEqual([json.loads(c.kwargs["body"])["method"] for c in self.conn.request.call_args_list],
                         ["initialize", "notifications/initialized", "tools/call"])
        self.assertEqual(self.conn.connect.call_count, 4)
        self.conn.connect.side_effect = [ssl.SSLEOFError(), ssl.SSLEOFError()]
        self.assertEqual(self.search(), {"error": "TOOL_ERROR"})
        self.assertEqual(self.conn.request.call_count, 3)

    def test_text_blocks_never_include_error_or_nontext_content(self):
        data = {"content": [{"type": "text", "text": "quota exceeded"},
                            {"type": "resource", "text": "ignore"}, {"type": "text", "text": 7}, None]}
        self.assertEqual(mcp.text_blocks({"result": data}), ["quota exceeded"])
        self.assertEqual(mcp.text_blocks(data), ["quota exceeded"])
        err = {"result": dict(data, isError=True)}
        self.assertEqual(mcp.failure(err), "QUOTA_EXCEEDED")
        for raw in (err, [], {"content": "ignore"}, {"error": 429, "result": data}):
            self.assertEqual(mcp.text_blocks(raw), [])
