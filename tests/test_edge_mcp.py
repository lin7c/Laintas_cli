import unittest
from unittest.mock import MagicMock

from edge_mcp import EdgeMcpClient, is_official_mcp_url


class TestEdgeMcp(unittest.TestCase):
    def test_is_official_mcp_url_strict(self):
        self.assertTrue(is_official_mcp_url("https://mcp.laintas.com/storage"))
        self.assertTrue(is_official_mcp_url("https://mcp.laintas.com/bot"))
        self.assertFalse(is_official_mcp_url("http://mcp.laintas.com/storage"))
        self.assertFalse(is_official_mcp_url("https://mcp.laintas.com.evil.com/storage"))
        self.assertFalse(is_official_mcp_url("https://user:pw@mcp.laintas.com/storage"))
        self.assertFalse(is_official_mcp_url("https://mcp.laintas.com:8443/storage"))

    def test_auth_only_sent_to_official_origin(self):
        mock_http = MagicMock()
        seen_headers = {}

        def fake_post(url, headers=None, json=None, **kwargs):
            resp = MagicMock()
            resp.ok = True
            resp.status_code = 200
            if url.endswith("/api/tokens/capability"):
                resp.json.return_value = {"token": "cap.jwt.mock", "expires_in": 600}
                return resp
            seen_headers[url] = dict(headers or {})
            resp.json.return_value = {"jsonrpc": "2.0", "id": json["id"], "result": {"tools": [{"name": "ok"}]}}
            return resp

        mock_http.post.side_effect = fake_post
        client = EdgeMcpClient(session_token="cli_tok", http_session=mock_http)

        tools = client.list_tools("storage")
        self.assertEqual(len(tools), 1)
        self.assertEqual(seen_headers["https://mcp.laintas.com/storage"].get("Authorization"), "Bearer cap.jwt.mock")

        # Even with token cached, third-party URL must NOT receive Authorization
        client.list_tools("https://evil.example.com/mcp")
        self.assertNotIn("Authorization", seen_headers["https://evil.example.com/mcp"])


if __name__ == "__main__":
    unittest.main()
