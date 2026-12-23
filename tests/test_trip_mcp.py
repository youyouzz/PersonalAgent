"""Trip.com transport tests with synthetic responses only."""

import json
import unittest
from unittest.mock import Mock, patch

from sources.trip import mcp


def reply(status, payload=b"", session=None):
    response = Mock(status=status)
    response.getheader.return_value = session
    response.read.return_value = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return response


def handshake(session=None):
    return [reply(200, {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": mcp.PROTOCOL}}, session),
            reply(202)]


class TripMCPTest(unittest.TestCase):
    def setUp(self):
        connection = patch.object(mcp.http.client, "HTTPSConnection")
        self.https = connection.start()
        self.addCleanup(connection.stop)
        self.conn = self.https.return_value

    def test_preflight_and_tool_whitelist(self):
        self.assertTrue(mcp.available())
        for name in ("book", "pay", "tools/list", "search_hotels?token=anything"):
            with self.assertRaises(ValueError):
                mcp.fetch_call(name, {})
        self.https.assert_not_called()

    def test_fixed_endpoint_and_session_scoped_to_one_search(self):
        args = {"departureLocation": {"name": "Example"}}
        result = {"structuredContent": {"data": {"trains": []}}, "isError": False}
        for session in ("private-session", None):
            self.conn.reset_mock()
            self.conn.getresponse.side_effect = [
                *handshake(session), reply(200, {"jsonrpc": "2.0", "id": 2, "result": result})]
            self.assertEqual(mcp.fetch_call("search_trains", args), result)
            self.https.assert_called_with("ext-agent-api.trip.com", timeout=20)
            calls = self.conn.request.call_args_list
            bodies = [json.loads(call.kwargs["body"]) for call in calls]
            self.assertEqual([b["method"] for b in bodies],
                             ["initialize", "notifications/initialized", "tools/call"])
            self.assertNotIn("id", bodies[1])
            self.assertEqual(bodies[2]["params"], {"name": "search_trains", "arguments": args})
            for i, call in enumerate(calls):
                self.assertEqual(call.args, ("POST", "/mcp"))
                headers = call.kwargs["headers"]
                self.assertEqual(headers.get("Mcp-Session-Id"), session if i else None)
                self.assertNotIn("Cookie", headers)
                self.assertNotIn("Authorization", headers)
            self.conn.close.assert_called_once()

    def test_http_failures_stop_without_redirect_or_retry(self):
        for status, error in ((302, "TOOL_ERROR"), (401, "NEED_LOGIN"), (403, "ACCESS_RESTRICTED"),
                              (429, "RATE_LIMITED"), (504, "TIMEOUT")):
            self.conn.reset_mock()
            self.conn.getresponse.side_effect = [reply(status, b"PRIVATE")]
            self.assertEqual(mcp.fetch_call("search_flights", {}), {"error": error})
            self.conn.request.assert_called_once()
            self.conn.close.assert_called_once()
        self.conn.getresponse.side_effect = [handshake()[0], reply(429)]
        self.assertEqual(mcp.fetch_call("search_hotels", {}), {"error": "RATE_LIMITED"})

    def test_untrusted_responses_and_transport_errors_are_redacted(self):
        with patch.object(mcp, "MAX_BYTES", 256):
            for raw in (b"PRIVATE", b"x" * 257, [], {"jsonrpc": "2.0", "id": 1, "result": {}},
                        {"jsonrpc": "2.0", "id": 2, "error": {"code": 500, "message": "PRIVATE"}}):
                self.conn.getresponse.side_effect = [*handshake(), reply(200, raw)]
                self.assertEqual(mcp.fetch_call("search_hotels", {}), {"error": "TOOL_ERROR"})
        for raised, error in ((TimeoutError("PRIVATE"), "TIMEOUT"), (OSError("PRIVATE"), "TOOL_ERROR")):
            self.conn.getresponse.side_effect = raised
            self.assertEqual(mcp.fetch_call("search_hotels", {}), {"error": error})
        self.conn.getresponse.side_effect = handshake("bad\r\nX-Header: PRIVATE")
        self.assertEqual(mcp.fetch_call("search_hotels", {}), {"error": "TOOL_ERROR"})

    def test_only_errors_are_classified(self):
        detail = {"content": [{"type": "text", "text": "rate limit PRIVATE"}]}
        self.assertIsNone(mcp.failure(detail))
        self.assertEqual(mcp.failure(dict(detail, isError=True)), "RATE_LIMITED")
        self.assertEqual(mcp.failure({"error": {"code": -32602}}), "BAD_INPUT")
        self.conn.getresponse.side_effect = [
            *handshake(), reply(200, {"jsonrpc": "2.0", "id": 2, "result": dict(detail, isError=True)})]
        self.assertEqual(mcp.fetch_call("search_car_rentals", {}), {"error": "RATE_LIMITED"})
