from email.message import Message
import socket
import unittest
from unittest.mock import MagicMock, patch
import urllib.request

from webapp.web_tools import (
    MAX_PAGE_BYTES, MAX_TOOL_CALLS, WebToolError, WebTools, _PublicRedirectHandler,
    _public_connection, normalize_url, read_webpage, search_web,
)


def webpage_response(body, *, content_type="text/html; charset=utf-8", url="https://example.com/report"):
    response = MagicMock()
    response.__enter__.return_value = response
    response.headers = Message()
    response.headers["Content-Type"] = content_type
    response.geturl.return_value = url
    response.read1.side_effect = [body, b""]
    return response


def dns_record(address):
    return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 443))


class PublicWebTests(unittest.TestCase):
    def test_internal_addresses_credentials_and_non_web_urls_are_rejected(self):
        for url in ("file:///etc/passwd", "http://localhost", "http://10.0.0.1", "http://127.1",
                    "http://[::1]", "http://[::ffff:127.0.0.1]", "http://169.254.169.254/",
                    "https://user:pass@example.com/", "http://service.internal/", "http://service/",
                    "https://example.com:8080/", "https://example.com/\nheader"):
            with self.subTest(url=url), self.assertRaises(WebToolError):
                normalize_url(url)
        self.assertEqual("https://example.com/", normalize_url("https://EXAMPLE.COM:443/#section"))

    def test_dns_with_any_private_address_is_rejected_before_connecting(self):
        with patch("webapp.web_tools.socket.getaddrinfo", return_value=[dns_record("93.184.216.34"), dns_record("10.0.0.1")]), \
                patch("webapp.web_tools.socket.socket") as connection:
            with self.assertRaises(WebToolError):
                _public_connection(("example.com", 443), 2)
        connection.assert_not_called()

    def test_connection_is_pinned_to_the_checked_address(self):
        with patch("webapp.web_tools.socket.getaddrinfo", return_value=[dns_record("93.184.216.34")]) as resolve, \
                patch("webapp.web_tools.socket.socket") as connection:
            self.assertIs(connection.return_value, _public_connection(("example.com", 443), 2))
        resolve.assert_called_once()
        connection.return_value.connect.assert_called_once_with(("93.184.216.34", 443))

    def test_fake_dns_proxy_answers_use_verified_public_dns_instead_of_connecting_to_fake_ip(self):
        with patch("webapp.web_tools.socket.getaddrinfo", return_value=[dns_record("198.18.1.2")]), \
                patch("webapp.web_tools._public_dns_records", return_value=[dns_record("93.184.216.34")]) as public_dns, \
                patch("webapp.web_tools.socket.socket") as connection:
            _public_connection(("example.com", 443), 2)
        public_dns.assert_called_once_with("example.com", 443, 2)
        connection.return_value.connect.assert_called_once_with(("93.184.216.34", 443))

    def test_redirect_to_internal_network_is_rejected(self):
        handler = _PublicRedirectHandler()
        for target in ("http://127.0.0.1/", "file:///etc/passwd", "http://service.local/"):
            with self.subTest(target=target), self.assertRaises(WebToolError):
                handler.redirect_request(urllib.request.Request("https://example.com"), None, 302, "Found", {}, target)

    def test_search_normalizes_deduplicates_and_filters_results(self):
        rows = [{"title": "官方资料", "href": "https://example.com/#one", "body": "内容"},
                {"title": "重复", "href": "https://example.com/#two", "body": "内容"},
                {"title": "内部", "href": "http://127.0.0.1/", "body": "不应返回"}]
        with patch("webapp.web_tools.DDGS") as search:
            search.return_value.text.return_value = rows
            result = search_web("测试")
        self.assertEqual(1, len(result["results"]))
        self.assertEqual("https://example.com/", result["results"][0]["url"])

    def test_reader_extracts_main_text_and_removes_scripts_and_navigation(self):
        body = "<html><title>测试报告</title><body><nav>导航</nav><main><h1>正文标题</h1><p>真实内容</p><script>不要执行</script></main></body></html>".encode()
        with patch("webapp.web_tools.urllib.request.build_opener") as opener:
            opener.return_value.open.return_value = webpage_response(body)
            result = read_webpage("https://example.com/old", max_chars=100)
        self.assertEqual("测试报告", result["title"])
        self.assertEqual("正文标题 真实内容", result["text"])
        self.assertEqual("https://example.com/report", result["url"])
        self.assertFalse(result["truncated"])

    def test_reader_encodes_unicode_url_without_encoding_existing_escapes_again(self):
        url = "https://example.com/报价%20表?套餐=团队版&seats=8"
        encoded = ("https://example.com/%E6%8A%A5%E4%BB%B7%20%E8%A1%A8"
                   "?%E5%A5%97%E9%A4%90=%E5%9B%A2%E9%98%9F%E7%89%88&seats=8")
        with patch("webapp.web_tools.urllib.request.build_opener") as opener:
            opener.return_value.open.return_value = webpage_response(b"pricing", url=encoded)
            result = read_webpage(url)
        self.assertEqual(encoded, opener.return_value.open.call_args.args[0].full_url)
        self.assertEqual(encoded, result["url"])

    def test_reader_limits_text_and_rejects_non_web_or_oversized_content(self):
        with patch("webapp.web_tools.urllib.request.build_opener") as opener:
            opener.return_value.open.return_value = webpage_response(b"abcdef", content_type="text/plain")
            result = read_webpage("https://example.com/", max_chars=3)
            self.assertEqual("abc", result["text"])
            self.assertTrue(result["truncated"])
            for response in (webpage_response(b"pdf", content_type="application/pdf"),
                             webpage_response(b"x" * (MAX_PAGE_BYTES + 1), content_type="text/plain")):
                opener.return_value.open.return_value = response
                with self.assertRaises(WebToolError):
                    read_webpage("https://example.com/")


class ToolSessionTests(unittest.TestCase):
    def test_only_the_two_validated_tools_can_execute(self):
        tools = WebTools()
        with patch("webapp.web_tools.search_web") as search:
            for name, args in (("shell", {"command": "whoami"}), ("search_web", {"query": "x", "max_results": 6}),
                               ("search_web", {"query": "x", "max_results": True}), ("read_webpage", {"url": "x", "extra": 1}),
                               ("search_web", None)):
                self.assertIn("error", tools.execute(name, args, timeout=2))
        search.assert_not_called()

    def test_search_or_failed_reads_do_not_authorize_citations(self):
        tools = WebTools()
        with patch("webapp.web_tools.search_web", return_value={"results": [{"url": "https://example.com/"}]}), \
                patch("webapp.web_tools.read_webpage", side_effect=WebToolError("读取失败")):
            tools.execute("search_web", {"query": "x"}, timeout=2)
            tools.execute("read_webpage", {"url": "https://example.com/"}, timeout=2)
        with self.assertRaises(WebToolError):
            tools.check_sources({"sources": [{"url": "https://example.com/"}]})

    def test_successful_reads_are_cached_and_authorize_requested_and_final_urls(self):
        tools = WebTools()
        result = {"url": "https://example.com/report", "title": "报告", "text": "公开内容", "truncated": False}
        with patch("webapp.web_tools.read_webpage", return_value=result) as reader:
            for _ in range(2):
                self.assertEqual(result, tools.execute("read_webpage", {"url": "https://example.com/old"}, timeout=2))
        reader.assert_called_once()
        tools.check_sources({"sources": [{"url": "https://example.com/old#section"}, {"url": result["url"]}]})
        self.assertEqual([result], tools.evidence)

    def test_call_budget_stops_network_requests(self):
        tools = WebTools()
        with patch("webapp.web_tools.search_web", return_value={"results": []}) as search:
            for index in range(MAX_TOOL_CALLS):
                tools.execute("search_web", {"query": str(index)}, timeout=2)
            self.assertIn("error", tools.execute("search_web", {"query": "extra"}, timeout=2))
        self.assertEqual(MAX_TOOL_CALLS, search.call_count)


if __name__ == "__main__":
    unittest.main()
