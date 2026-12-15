"""Public URL identities and address policy, independent of transport and HTTP views."""
import ipaddress
from urllib.parse import urlsplit, urlunsplit

def is_public_ip(address_text):
    """Return True only for globally routable unicast addresses (rejecting private/loopback/mapped)."""
    try:
        ip = ipaddress.ip_address(address_text)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )

def canonical_url(value):
    if (
        not value
        or len(value) > 2048
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError("Enter a public HTTP or HTTPS URL (up to 2048 characters).")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError as error:
        raise ValueError("Enter a valid public URL.") from error
    if port == 0:
        raise ValueError("Enter a valid public URL.")
    if parts.scheme.lower() not in ("http", "https") or not host or parts.username or parts.password:
        raise ValueError("Enter a public HTTP or HTTPS URL without credentials.")
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise ValueError("Enter a public URL.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or any(not part for part in host.split(".")):
            raise ValueError("Enter a public URL.") from None
    else:
        if not is_public_ip(host):
            raise ValueError("Enter a public URL.")
    default_port = 80 if parts.scheme.lower() == "http" else 443
    authority = host if port in (None, default_port) else f"{host}:{port}"
    if ":" in host:
        authority = f"[{host}]" if port in (None, default_port) else f"[{host}]:{port}"
    return urlunsplit((parts.scheme.lower(), authority, parts.path or "/", parts.query, ""))
