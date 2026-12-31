"""Public URL identities and address policy, independent of transport and HTTP views."""
from dataclasses import dataclass
import ipaddress
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

TRACKING_QUERY_PARAMS = frozenset({
    "fbclid",
    "gclid",
    "gbraid",
    "wbraid",
    "dclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
    "igshid",
    "igsh",
    "twclid",
    "yclid",
    "ttclid",
    "li_fat_id",
    "ref_src",
    "ref_url",
    "_hsenc",
    "_hsmi",
    "mkt_tok",
    "vero_id",
    "vero_conv",
    "oly_anon_id",
    "oly_enc_id",
    "wickedid",
    "rb_clickid",
    "s_cid",
})

_ARXIV_ID_CORE = r"(?P<base>\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?P<version>v[1-9]\d*)?"
_ARXIV_ID_RE = re.compile(rf"^{_ARXIV_ID_CORE}$")
_ARXIV_PATH_RE = re.compile(rf"^/(?P<variant>abs|html|pdf)/{_ARXIV_ID_CORE}(?P<pdf_ext>\.pdf)?/?$")
_ARXIV_HOSTS = frozenset({"arxiv.org", "www.arxiv.org"})
_DOI_HOSTS = frozenset({"doi.org", "dx.doi.org", "www.doi.org"})
_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.(.+)$", re.IGNORECASE)
_MULTI_SLASH_RE = re.compile(r"/{2,}")


@dataclass(frozen=True)
class ArxivRef:
    base_id: str
    version: str | None
    variant: str

    @property
    def versioned_id(self) -> str:
        return f"{self.base_id}{self.version}" if self.version else self.base_id

    @property
    def html_url(self) -> str:
        return f"https://arxiv.org/html/{self.versioned_id}"

    @property
    def abs_url(self) -> str:
        return f"https://arxiv.org/abs/{self.versioned_id}"

    @property
    def canonical_abs_url(self) -> str:
        return f"https://arxiv.org/abs/{self.base_id}"


@dataclass(frozen=True)
class WorkIdentity:
    canonical_url: str
    arxiv_id: str | None = None
    arxiv_version: str | None = None
    doi: str | None = None


def _is_tracking_param(key: str) -> bool:
    key_low = key.lower()
    return key_low.startswith("utm_") or key_low in TRACKING_QUERY_PARAMS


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


def validate_public_url(value):
    """Validate public URL policy while preserving exact path trailing slashes and query strings."""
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


def canonical_url(value):
    """Return a normalized public URL identity with tracking parameters stripped."""
    validated = validate_public_url(value)
    parts = urlsplit(validated)
    path = _MULTI_SLASH_RE.sub("/", parts.path or "/")
    if path != "/":
        path = path.rstrip("/") or "/"
    query = ""
    if parts.query:
        kept = [
            (key, val)
            for key, val in parse_qsl(parts.query, keep_blank_values=True)
            if not _is_tracking_param(key)
        ]
        if kept:
            kept.sort()
            query = urlencode(kept, doseq=False)
    return urlunsplit((parts.scheme, parts.netloc, path, query, ""))


def parse_arxiv_id(raw) -> tuple[str, str | None] | None:
    """Parse a modern or legacy arXiv identifier into (base_id, optional_version)."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.lower().startswith("arxiv:"):
        text = text[6:].strip()
    match = _ARXIV_ID_RE.fullmatch(text)
    if not match:
        return None
    return match.group("base"), match.group("version")


def parse_arxiv_url(value) -> ArxivRef | None:
    """Parse a canonical arXiv paper URL across /abs/, /html/, and /pdf/ routes."""
    try:
        validated = validate_public_url(value)
    except ValueError:
        return None
    parts = urlsplit(validated)
    if parts.hostname not in _ARXIV_HOSTS or parts.port is not None:
        return None
    path = _MULTI_SLASH_RE.sub("/", parts.path or "/")
    match = _ARXIV_PATH_RE.fullmatch(path)
    if not match:
        return None
    variant = match.group("variant")
    if match.group("pdf_ext") and variant != "pdf":
        return None
    return ArxivRef(
        base_id=match.group("base"),
        version=match.group("version"),
        variant=variant,
    )


def normalize_doi(raw) -> str | None:
    """Normalize a bare, doi:-prefixed, or doi.org-prefixed DOI string to lowercase."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    lower = text.lower()
    if lower.startswith("doi:"):
        text = text[4:].strip()
    elif lower.startswith(("http://", "https://")):
        extracted = extract_doi_from_url(text)
        return extracted
    if any(ch.isspace() for ch in text):
        return None
    if not _DOI_RE.fullmatch(text):
        return None
    return text.lower()


def extract_doi_from_url(value) -> str | None:
    """Extract and normalize a DOI from a public doi.org URL."""
    try:
        validated = validate_public_url(value)
    except ValueError:
        return None
    parts = urlsplit(validated)
    if parts.hostname not in _DOI_HOSTS or parts.port is not None:
        return None
    path = unquote(parts.path or "").lstrip("/").strip()
    if not path or any(ch.isspace() for ch in path):
        return None
    if not _DOI_RE.fullmatch(path):
        return None
    return path.lower()


def arxiv_id_from_doi(doi) -> tuple[str, str | None] | None:
    """Extract an arXiv (base_id, optional_version) pair from an arXiv DataCite DOI."""
    normalized = normalize_doi(doi)
    if not normalized:
        return None
    match = _ARXIV_DOI_RE.fullmatch(normalized)
    if not match:
        return None
    return parse_arxiv_id(match.group(1))


def work_identity_for_url(value) -> WorkIdentity:
    """Compute canonical URL and any intrinsic arXiv/DOI work identifiers."""
    canonical = canonical_url(value)
    arxiv_ref = parse_arxiv_url(canonical)
    if arxiv_ref is not None:
        return WorkIdentity(
            canonical_url=canonical,
            arxiv_id=arxiv_ref.base_id,
            arxiv_version=arxiv_ref.version,
        )
    doi = extract_doi_from_url(canonical)
    if doi is not None:
        parsed_arxiv = arxiv_id_from_doi(doi)
        if parsed_arxiv is not None:
            return WorkIdentity(
                canonical_url=canonical,
                arxiv_id=parsed_arxiv[0],
                arxiv_version=parsed_arxiv[1],
                doi=doi,
            )
        return WorkIdentity(canonical_url=canonical, doi=doi)
    return WorkIdentity(canonical_url=canonical)


def work_dedup_key(value) -> str:
    """Return a stable convergence key for identical works across URL variants."""
    ident = work_identity_for_url(value)
    if ident.arxiv_id:
        return f"arxiv:{ident.arxiv_id}"
    if ident.doi:
        return f"doi:{ident.doi}"
    return ident.canonical_url


def same_work_url(url_a, url_b) -> bool:
    """Return True when two public URLs resolve to the same canonical work identity."""
    return work_dedup_key(url_a) == work_dedup_key(url_b)
