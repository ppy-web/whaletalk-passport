"""请求鉴权、私网检查、日志脱敏与局域网 IP 枚举（仅标准库）。"""

from __future__ import annotations

import hmac
import ipaddress
import re
import secrets
import socket

_SHORT_CODE_RE = re.compile(r"^\d{4}$")
_TOKEN_WHITESPACE_RE = re.compile(r"[\s\x00-\x1f\x7f]")
_PRIVATE_V4_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
)
_PRIVATE_V6_NETWORKS = (
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _strip_zone(host: str) -> str:
    text = host.strip()
    if text.startswith("[") and "]" in text:
        text = text[1 : text.index("]")]
    if "%" in text:
        text = text.split("%", 1)[0]
    return text


def is_private_or_loopback(host: str | None) -> bool:
    """判断来访 IP 是否属于本机回环或私有局域网段。"""
    if not host:
        return False
    cleaned = _strip_zone(host)
    if cleaned.lower() == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv4Address):
        return any(addr in net for net in _PRIVATE_V4_NETWORKS)
    return any(addr in net for net in _PRIVATE_V6_NETWORKS)


def is_short_pairing_code(code: str) -> bool:
    """校验是否为 4 位纯数字短配对码。"""
    return bool(code and _SHORT_CODE_RE.fullmatch(code))


def validate_pairing_code(code: str) -> bool:
    """校验配对码或长令牌是否合法（4 位数字，或长度 >= 24 的非空白令牌）。"""
    if not code:
        return False
    if is_short_pairing_code(code):
        return True
    return len(code) >= 24 and not _TOKEN_WHITESPACE_RE.search(code)


def generate_pairing_code() -> str:
    """使用密码学安全随机数生成 4 位配对码。"""
    return f"{secrets.randbelow(10000):04d}"


def _extract_bearer_token(auth_header: str | None) -> str | None:
    if not auth_header:
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    if not token or _TOKEN_WHITESPACE_RE.search(token):
        return None
    return token


def authorize_request(
    peer_host: str | None,
    auth_header: str | None,
    origin_header: str | None,
    expected_code: str,
    *,
    allow_origin: bool = False,
) -> tuple[int, str]:
    """校验 HTTP/WebSocket 请求的来源与 Bearer 凭据，返回 (HTTP状态码, 原因)。"""
    if not allow_origin and origin_header is not None and origin_header.strip() != "":
        return 403, "origin-not-allowed"
    if is_short_pairing_code(expected_code) and not is_private_or_loopback(peer_host):
        return 403, "private-lan-required"
    provided = _extract_bearer_token(auth_header)
    if not provided or not hmac.compare_digest(provided, expected_code):
        return 401, "unauthorized"
    return 200, "ok"


def redact(text: str) -> str:
    """对日志文本中的 Bearer 凭据和敏感字段脱敏。"""
    text = re.sub(r"(?i)(Bearer\s+)\S+", r"\1[redacted]", text)
    return re.sub(
        r"""(?i)(["']?(?:accessToken|pairingCode|password|token|nonce|code)["']?\s*[:=]\s*)("[^"\n]*"|'[^'\n]*'|[^\s&,;]+)""",
        r"\1[redacted]",
        text,
    )


def _ip_priority(ip: str) -> tuple[int, str]:
    if ip.startswith("192.168.137."):
        return (0, ip)
    if ip.startswith("192.168."):
        return (1, ip)
    if ip.startswith("10."):
        return (2, ip)
    if ip.startswith("172."):
        return (3, ip)
    return (4, ip)


def list_lan_ipv4_addresses() -> list[str]:
    """枚举本机可用的私有局域网/热点 IPv4 地址。"""
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            try:
                addr = ipaddress.IPv4Address(ip)
            except ValueError:
                continue
            if addr.is_private and not addr.is_loopback and not addr.is_link_local:
                found.add(ip)
    except OSError:
        pass

    # 补充通过默认路由探测出的本机出口 IP（即使 hostname 未解析到它）。
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 80))
            ip = sock.getsockname()[0]
            addr = ipaddress.IPv4Address(ip)
            if addr.is_private and not addr.is_loopback and not addr.is_link_local:
                found.add(ip)
    except OSError:
        pass

    return sorted(found, key=_ip_priority)
