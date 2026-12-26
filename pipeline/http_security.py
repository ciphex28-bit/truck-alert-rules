"""Hardened HTTPS fetching, robots.txt checking, and bounded XML/ZIP/GZIP helpers."""

from __future__ import annotations

from dataclasses import dataclass
import gzip
import hashlib
import io
import re
import time
from urllib.error import HTTPError
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET
import zipfile

from pipeline.schema import is_official_https_url

USER_AGENT = "TruckAlert-WeeklyBot/1.0 (+https://github.com/ciphex28-bit/Truck-Alert)"
BOE_HOSTS = frozenset({"www.boe.es", "boe.es"})
DEFAULT_TIMEOUT_SECONDS = 45
ROBOTS_TIMEOUT_SECONDS = 8
DEFAULT_MAX_DOWNLOAD_BYTES = 35 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_ZIP_ENTRIES = 512
MAX_XML_UNCOMPRESSED_BYTES = 25 * 1024 * 1024

_DOCTYPE_OR_ENTITY_RE = re.compile(rb"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_SAFE_BMJ_DOCTYPE_RE = re.compile(
    rb'<!DOCTYPE\s+dokumente\s+SYSTEM\s+"https?://www\.gesetze-im-internet\.de/dtd/[^"\[\]<>]+">\s*',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FetchResult:
    status_code: int
    final_url: str
    content_type: str
    etag: str | None
    last_modified: str | None
    body: bytes
    sha256: str


class _AllowlistedRedirectHandler(HTTPRedirectHandler):
    """Rejects any HTTP redirect leaving the official HTTPS host allowlist."""

    def __init__(self, max_redirects: int = MAX_REDIRECTS) -> None:
        super().__init__()
        self._max_redirects = max_redirects
        self._hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._hops += 1
        if self._hops > self._max_redirects:
            raise PermissionError(f"Exceeded max redirects ({self._max_redirects})")
        resolved = urljoin(req.full_url, newurl)
        if not is_official_https_url(resolved):
            raise PermissionError(f"Blocked redirect to non-allowlisted URL: {resolved}")
        return super().redirect_request(req, fp, code, msg, headers, resolved)


class SafeHttpClient:
    """HTTPS-only client enforcing official host allowlist, size caps, and polite robots.txt checks."""

    def __init__(self, user_agent: str = USER_AGENT, timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS) -> None:
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds
        self._robots_cache: dict[str, tuple[RobotFileParser | None, float]] = {}

    def check_robots_allowed(self, url: str) -> tuple[bool, float]:
        """Return (allowed, crawl_delay_seconds) per origin robots.txt; 404 means allowed."""
        parsed = urlparse(url)
        origin = f"https://{parsed.hostname}"
        if origin not in self._robots_cache:
            robots_url = f"{origin}/robots.txt"
            rp: RobotFileParser | None = None
            delay = 0.0
            try:
                robots_limit = 512 * 1024 if parsed.hostname in BOE_HOSTS else 256 * 1024
                res = self.get_bytes(robots_url, max_bytes=robots_limit, check_robots=False, timeout_override=ROBOTS_TIMEOUT_SECONDS)
                if res.status_code == 200:
                    rp = RobotFileParser()
                    rp.parse(res.body.decode("utf-8", errors="replace").splitlines())
                    raw_delay = rp.crawl_delay(self.user_agent) or rp.crawl_delay("*")
                    if raw_delay is not None:
                        delay = float(raw_delay) if parsed.hostname in BOE_HOSTS else min(float(raw_delay), 5.0)
            except HTTPError as err:
                if parsed.hostname in BOE_HOSTS and err.code != 404:
                    raise
            except Exception:
                if parsed.hostname in BOE_HOSTS:
                    raise
                rp = None
            self._robots_cache[origin] = (rp, delay)

        rp, delay = self._robots_cache[origin]
        if rp is None:
            return True, delay
        return rp.can_fetch(self.user_agent, url), delay

    def get_bytes(
        self,
        url: str,
        *,
        max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
        headers: dict[str, str] | None = None,
        check_robots: bool = True,
        timeout_override: int | None = None,
    ) -> FetchResult:
        if not is_official_https_url(url):
            raise PermissionError(f"Blocked non-official or non-HTTPS URL: {url}")

        if check_robots:
            allowed, delay = self.check_robots_allowed(url)
            if not allowed:
                raise PermissionError(f"Blocked by robots.txt: {url}")
            if delay > 0:
                time.sleep(delay)

        req_headers = {"User-Agent": self.user_agent, "Accept-Encoding": "identity"}
        if headers:
            req_headers.update(headers)
        request = Request(url, headers=req_headers, method="GET")

        last_err: Exception | None = None
        # BOE retries at the document level, once on the other official host.
        boe = urlparse(url).hostname in BOE_HOSTS
        attempts = 1 if boe else 3
        timeout = timeout_override if timeout_override is not None else (min(self.timeout_seconds, 15 if check_robots else 8) if boe else self.timeout_seconds)
        for attempt in range(attempts):
            try:
                opener = build_opener(_AllowlistedRedirectHandler())
                with opener.open(request, timeout=timeout) as resp:
                    final_url = resp.geturl()
                    if not is_official_https_url(final_url):
                        raise PermissionError(f"Final URL outside official allowlist: {final_url}")

                    declared_len = resp.headers.get("Content-Length")
                    if declared_len and declared_len.isdigit() and int(declared_len) > max_bytes:
                        raise ValueError(f"Response Content-Length {declared_len} exceeds limit {max_bytes}")

                    chunks: list[bytes] = []
                    total = 0
                    while True:
                        chunk = resp.read(64 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            raise ValueError(f"Streamed response exceeded limit {max_bytes} bytes")
                        chunks.append(chunk)

                    body = b"".join(chunks)
                    return FetchResult(
                        status_code=getattr(resp, "status", 200),
                        final_url=final_url,
                        content_type=resp.headers.get("Content-Type", ""),
                        etag=resp.headers.get("ETag"),
                        last_modified=resp.headers.get("Last-Modified"),
                        body=body,
                        sha256=hashlib.sha256(body).hexdigest(),
                    )
            except (PermissionError, ValueError):
                raise
            except HTTPError as err:
                if 400 <= err.code < 500:
                    raise
                last_err = err
            except Exception as err:
                last_err = err
            if attempt + 1 < attempts:
                time.sleep(1.5 * (attempt + 1))

        assert last_err is not None
        raise last_err


def reject_doctype_xxe(xml_bytes: bytes) -> None:
    """Reject any XML containing DOCTYPE or ENTITY declarations across the full payload."""
    if _DOCTYPE_OR_ENTITY_RE.search(xml_bytes):
        raise PermissionError("XML payload contains forbidden DOCTYPE or ENTITY declaration")


def parse_xml_safe(xml_bytes: bytes, *, allow_bmj_dtd: bool = False) -> ET.Element:
    """Parse XML strictly after checking for forbidden DOCTYPE/ENTITY declarations."""
    payload = xml_bytes
    if allow_bmj_dtd:
        payload = _SAFE_BMJ_DOCTYPE_RE.sub(b"", payload, count=1)
    reject_doctype_xxe(payload)
    return ET.fromstring(payload)


def extract_primary_xml_from_zip(zip_bytes: bytes, max_uncompressed: int = MAX_XML_UNCOMPRESSED_BYTES) -> bytes:
    """Safely extract the primary XML file from a ZIP archive with traversal and ZIP-bomb checks."""
    if len(zip_bytes) < 4 or zip_bytes[:2] != b"PK":
        raise ValueError("Archive does not start with valid ZIP signature")
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise PermissionError(f"ZIP archive has too many entries ({len(infos)} > {MAX_ZIP_ENTRIES})")
        total = 0
        for info in infos:
            name = info.filename
            if ".." in name or name.startswith("/") or name.startswith("\\"):
                raise PermissionError(f"Forbidden ZIP entry path: {name}")
            if not info.is_dir() and name.lower().endswith(".xml"):
                with zf.open(info, "r") as entry_fp:
                    out = bytearray()
                    while True:
                        block = entry_fp.read(32 * 1024)
                        if not block:
                            break
                        total += len(block)
                        if total > max_uncompressed:
                            raise PermissionError(f"Uncompressed XML exceeded safety cap ({max_uncompressed} bytes)")
                        out.extend(block)
                return bytes(out)
    raise ValueError("ZIP archive contains no XML entry")


def decompress_gzip_bounded(gz_bytes: bytes, max_uncompressed: int = 40 * 1024 * 1024) -> bytes:
    """Decompress GZIP bytes while enforcing a strict maximum uncompressed byte limit."""
    if len(gz_bytes) < 2 or gz_bytes[:2] != b"\x1f\x8b":
        return gz_bytes
    out = bytearray()
    with gzip.GzipFile(fileobj=io.BytesIO(gz_bytes), mode="rb") as gzf:
        while True:
            chunk = gzf.read(64 * 1024)
            if not chunk:
                break
            if len(out) + len(chunk) > max_uncompressed:
                raise PermissionError(f"Decompressed GZIP exceeded security cap ({max_uncompressed} bytes)")
            out.extend(chunk)
    return bytes(out)
