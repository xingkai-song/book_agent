# LLM 配置与 OpenAI 兼容客户端单元测试。
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import unittest
from unittest.mock import patch

from backend.engine.ports import ModelRequestError
from backend.infrastructure.llm import Settings, public_base_url, request_model
from tests.fixtures import MockModelState, running, start_mock_model_server


class RequestModelTest(unittest.TestCase):
    def test_public_base_url_rejects_unsafe_and_ambiguous_addresses(self):
        self.assertEqual(public_base_url("https://api.example.org:8443/custom/v1/"),
                         "https://api.example.org:8443/custom/v1")
        for address in ("127.0.0.1", "localhost", "10.1.2.3", "[::1]", "[::ffff:127.0.0.1]", "169.254.169.254",
                        "100.64.0.1", "224.0.0.1", "db", "host.docker.internal", "user:pass@example.org",
                        "example.org:0", "example.org:99999", "example.org#token", "example.org?token",
                        "example.org\\@host", "example.org%2f", "example.org\n", "127.1", "2130706433"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                public_base_url("https://" + address + "/v1")

    def test_byok_blocks_private_dns_answers_and_mixed_results_before_connecting(self):
        config = Settings("https://model.example/v1", "private-key", "m", public_only=True)
        def address(ip):
            return socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)
        for addresses in ([address("127.0.0.1")], [address("8.8.8.8"), address("192.168.1.2")]):
            with patch("socket.getaddrinfo", return_value=addresses) as lookup, patch("socket.socket.connect") as connect:
                with self.assertRaises(ModelRequestError):
                    request_model(config, {"messages": []})
                lookup.assert_called_once_with("model.example", 443, type=socket.SOCK_STREAM)
                connect.assert_not_called()

    def test_byok_connects_to_checked_ip_with_original_tls_hostname(self):
        config = Settings("https://model.example/v1", "private-key", "m", public_only=True)
        address = socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)
        with (patch("socket.getaddrinfo", return_value=[address]) as lookup,
              patch("socket.socket.connect") as connect,
              patch("ssl.SSLContext.wrap_socket", side_effect=OSError("stop before sending")) as tls):
            with self.assertRaises(ModelRequestError):
                request_model(config, {"messages": []})
            lookup.assert_called_once()
            connect.assert_called_once_with(address[-1])
            self.assertEqual(tls.call_args.kwargs["server_hostname"], "model.example")

    def test_request_model_success_errors_and_no_redirect(self) -> None:
        with self.assertRaises(ValueError):
            request_model(Settings("http://127.0.0.1:1/v1", "", "m"), {"messages": []})

        state: MockModelState = MockModelState()
        state.replies.append({"role": "assistant", "content": "回答完毕"})
        with running(start_mock_model_server(state)) as server:
            url: str = f"http://127.0.0.1:{server.server_port}/v1"
            msg = request_model(Settings(url, "k", "mock-model"), {"messages": [{"role": "user", "content": "hi"}]})
            self.assertEqual(msg["content"], "回答完毕")
            self.assertEqual(state.requests[0]["model"], "mock-model")

            state.status_override = 500
            with self.assertRaises(ModelRequestError):
                request_model(Settings(url, "k", "mock-model"), {"messages": []})

        class RedirectHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_POST(self) -> None:
                self.send_response(302)
                self.send_header("Location", "https://evil.example.com/steal")
                self.end_headers()

        with running(ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)) as redir:
            with self.assertRaises(ModelRequestError):
                request_model(
                    Settings(f"http://127.0.0.1:{redir.server_port}/v1", "k", "m"),
                    {"messages": []},
                )
