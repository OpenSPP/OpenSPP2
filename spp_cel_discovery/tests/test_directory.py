# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
import io
import ssl
from http.client import HTTPSConnection
from unittest.mock import MagicMock, patch

from odoo.tests import tagged
from odoo.tests.common import BaseCase

from ..services import directory


@tagged("post_install", "-at_install")
class TestDirectory(BaseCase):
    def setUp(self):
        super().setUp()
        self.client = directory.Directory("https://directory.example:8443/public/")
        self.socket = MagicMock()

        class TestConnection(HTTPSConnection):
            """Keep the fake connection local to this module."""

        self.enterContext(patch.object(directory, "HTTPSConnection", TestConnection))
        self.connect = self.enterContext(patch.object(TestConnection, "connect", autospec=True))
        self.connect.side_effect = self._connect

    def _connect(self, connection):
        connection.sock = self.socket

    def _respond(self, body=b"{}", status=200, headers=b"Content-Type: application/json"):
        reply = b"HTTP/1.1 %d Reply\r\n%s\r\n\r\n%s" % (status, headers, body)
        self.socket.makefile.return_value = io.BytesIO(reply)

    def test_only_the_operator_directory_receives_anonymous_queries(self):
        self._respond(
            b'{"items":[{"endpointUrl":"https://provider.example"}]}',
            headers=(b"Content-Type: application/json; charset=utf-8\r\nSet-Cookie: session=ignored"),
        )
        self.assertEqual(self.client.catalog(), {"items": [{"endpointUrl": "https://provider.example"}]})
        self._respond()
        self.client.catalog(origin_id="a+b", record_id="urn:x&b=1")
        self._respond(b'{"items":[]}')
        self.assertEqual(self.client.operations("urn:x&b=1"), {"items": []})
        self.assertEqual(self.connect.call_count, 3)
        self.assertEqual(self.socket.sendall.call_count, 3)
        queries = [
            "catalog?serviceKind=data-service",
            "catalog?serviceKind=data-service&originId=a%2Bb&recordId=urn%3Ax%26b%3D1",
            "operations?recordId=urn%3Ax%26b%3D1",
        ]
        for call, query in zip(self.socket.sendall.call_args_list, queries, strict=True):
            request = call.args[0].decode("ascii")
            self.assertTrue(request.startswith(f"GET /public/v1/{query} HTTP/1.1\r\n"))
            self.assertIn("\r\nHost: directory.example:8443\r\n", request)
            self.assertIn("\r\nAccept: application/json\r\n", request)
            self.assertNotIn("authorization:", request.lower())
            self.assertNotIn("cookie:", request.lower())
        connection = self.connect.call_args.args[0]
        self.assertTrue(connection._context.check_hostname)
        self.assertEqual(connection._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertGreater(connection.timeout, 0)
        self.assertLessEqual(connection.timeout, 10)

    def test_invalid_configuration_fails_before_connecting(self):
        for base in (
            None,
            "",
            "http://a.test",
            "https://",
            "https://a..test",
            "https://a.test:0",
            "https://a.test:65536",
            "https://a.test:",
            "https://user@a.test",
            "https://@a.test",
            "https://a.test?",
            "https://a.test#fragment",
            "https://a.test/a/../b",
            "https://a.test/%2e",
            "https://a.test//path",
            "https://a.test\\path",
            "https://a.test\n",
            "https://[bad",
        ):
            with self.subTest(base=base), self.assertRaises(directory.DirectoryError):
                directory.Directory(base)
        self.connect.assert_not_called()

    def test_invalid_filters_do_not_widen_a_query(self):
        for value in (None, False, "", " a", "a\nb", "x" * 4097):
            with self.subTest(value_type=type(value)), self.assertRaises(directory.DirectoryError):
                self.client.operations(value)
        with self.assertRaises(directory.DirectoryError):
            self.client.catalog(origin_id="")
        self.connect.assert_not_called()

    def test_non_success_including_redirect_is_terminal(self):
        for status in (204, 301, 302, 307, 308, 404, 503):
            self._respond(status=status, headers=b"Content-Type: application/json\r\nLocation: https://other.example")
            with self.subTest(status=status), self.assertRaises(directory.DirectoryError):
                self.client.catalog()
        self.assertEqual(self.connect.call_count, 7)

    def test_invalid_replies_are_rejected_without_exposing_contents(self):
        for body in (
            b'{"private":1,"private":2}',
            b'{"nested":[{"a":1,"a":2}]}',
            b'{"x":NaN}',
            b'{"x":Infinity}',
            b"[]",
            b"null",
            b"\xff",
            b"private",
            b"[" * 5000,
        ):
            self._respond(body)
            with self.subTest(body_size=len(body)), self.assertRaises(directory.DirectoryError) as error:
                self.client.catalog()
            self.assertNotIn("private", str(error.exception))

    def test_invalid_http_format(self):
        for headers in (
            b"Content-Type: text/html",
            b"Content-Type: application/json\r\nContent-Length: 99",
            b"Content-Type: application/json\r\nContent-Encoding: gzip",
        ):
            self._respond(headers=headers)
            with self.subTest(headers=headers), self.assertRaises(directory.DirectoryError):
                self.client.catalog()

    def test_response_limit_without_content_length(self):
        maximum = b"{}" + b" " * (4 * 1024 * 1024 - 2)
        self._respond(maximum)
        self.assertEqual(self.client.catalog(), {})
        self._respond(maximum + b" ")
        with self.assertRaises(directory.DirectoryError):
            self.client.catalog()

    def test_transport_errors_are_safe(self):
        self.connect.side_effect = TimeoutError("private")
        with self.assertRaises(directory.DirectoryError) as error:
            self.client.catalog()
        self.assertNotIn("private", str(error.exception))

    def test_default_port_does_not_reinterpret_ipv6_as_host_and_port(self):
        self._respond()
        directory.Directory("https://[2001:db8::1]").catalog()
        connection = self.connect.call_args.args[0]
        self.assertEqual((connection.host, connection.port), ("2001:db8::1", 443))

    def test_total_read_budget_rejects_a_slow_reply(self):
        self._respond()
        with patch.object(directory, "time") as clock:
            clock.monotonic.side_effect = [0, 11]
            with self.assertRaises(directory.DirectoryError):
                self.client.catalog()

    def test_validation_preserves_published_urls_without_dereferencing_them(self):
        for url in ("https://social.example/catalog.json", "https://api.example/govstack/registries/"):
            self.assertEqual(directory.validate_base_url(url), url)
        with self.assertRaises(directory.DirectoryError):
            directory.validate_base_url("https://api.example/?unsafe")
        self.connect.assert_not_called()
