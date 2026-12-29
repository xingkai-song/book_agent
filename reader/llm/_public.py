"""BYOK 地址由读者指定。只连接经过检查的公网 IP，TLS 和 Host 仍使用原域名。"""
from http.client import HTTPSConnection
from ipaddress import IPv6Address, ip_address
import re
import socket
import ssl
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, Request


def _public_ip(value: str) -> bool:
    ip = ip_address(value)
    if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
        return False
    if isinstance(ip, IPv6Address):
        # 禁止映射地址、过渡隧道和特殊用途前缀。
        return (ip.packed[0] & 0xe0 == 0x20 and not ip.ipv4_mapped
                and ip.sixtofour is None and ip.teredo is None)
    return True


def public_base_url(value: str) -> str:
    """保存时检查语法和 IP 字面量，DNS 结果在实际建连时检查。"""
    if not value.isascii() or any(not 33 <= ord(c) < 127 or c in "\\?#" for c in value):
        raise ValueError
    url = urlsplit(value)
    host = url.hostname
    if (url.scheme != "https" or not host or url.username is not None or url.port == 0
            or "%" in url.netloc):
        raise ValueError
    authority = f"[{host}]" if ":" in host else host
    if url.netloc.lower() != authority + (f":{url.port}" if url.port else ""):
        raise ValueError
    try:
        ip_address(host)
    except ValueError:
        labels = host.split(".")
        if (len(host) > 253 or len(labels) < 2 or host.endswith((".localhost", ".local", ".internal"))
                or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                       for label in labels) or not (labels[-1].isalpha() or labels[-1].startswith("xn--"))):
            raise ValueError
    else:
        if not _public_ip(host):
            raise ValueError
    base = value.rstrip("/")
    if base.lower().endswith("/chat/completions"):
        raise ValueError
    return base


def _public_addresses(host: str, port: int):
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses or any(not _public_ip(str(addr[0])) for *_, addr in addresses):
        raise OSError("模型地址必须解析到公网。")
    return addresses


class _PublicConnection(HTTPSConnection):
    def connect(self) -> None:
        addresses = _public_addresses(self.host, self.port)
        # 直接使用本次解析的 sockaddr，不再按域名二次解析。只在发出 HTTP 请求前尝试其他 IP。
        context = ssl.create_default_context()
        for family, kind, proto, _, addr in addresses:
            with socket.socket(family, kind, proto) as raw:
                raw.settimeout(self.timeout)
                try:
                    raw.connect(addr)
                except OSError:
                    continue
                self.sock = context.wrap_socket(raw, server_hostname=self.host)
                return
        raise OSError("无法连接模型服务。")


class PublicHTTPSHandler(HTTPSHandler):
    def https_open(self, req: Request):
        return self.do_open(_PublicConnection, req)
