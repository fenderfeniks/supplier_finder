import ipaddress
import socket
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def canonical_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            raise ValueError("Only public HTTP URLs are supported")
        if parts.port not in {None, 80, 443}:
            raise ValueError("Unsupported port")
        host = parts.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        if ":" in host:
            host = f"[{host}]"
        query = urlencode(
            [
                (k, v)
                for k, v in parse_qsl(parts.query)
                if not k.lower().startswith("utm_") and k.lower() not in {"gclid", "yclid"}
            ]
        )
        return urlunsplit((parts.scheme, host, parts.path or "/", query, ""))
    except (UnicodeError, AttributeError, TypeError) as exc:
        raise ValueError("Invalid URL") from exc


def domain_key(url: str) -> str:
    host = urlsplit(canonical_url(url)).hostname or ""
    return host.removeprefix("www.")


def assert_public_url(url: str) -> None:
    """Reject private/reserved destinations before each request and redirect.

    DNS is checked again for each HTTP request; infrastructure egress restrictions
    are still recommended against DNS rebinding in an internet-wide crawler.
    """
    parts = urlsplit(canonical_url(url))
    host = parts.hostname or ""
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("Непубличный адрес")
    try:
        addresses = socket.getaddrinfo(
            host, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM
        )
    except OSError:
        raise ValueError("Домен недоступен") from None
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Непубличный адрес")
