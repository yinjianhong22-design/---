"""Remote HTTP/HTTPS and restricted local/shared directory PDF fetching."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import httpx

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_CHUNK_SIZE = 65536
_URI_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]+://")


class PdfFetchError(RuntimeError):
    """Raised when validating, resolving, or downloading a PDF fails."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def derive_filename(ref: str, fallback: str = "document.pdf") -> str:
    """Extract a readable filename from an HTTP(S) URL or local/shared file path."""
    cleaned = ref.strip()
    if not cleaned:
        return fallback
    if cleaned.lower().startswith(("http://", "https://")):
        parsed = urlsplit(cleaned)
        candidate = PurePosixPath(unquote(parsed.path)).name.strip()
        return candidate or fallback
    candidate = PurePosixPath(cleaned.replace("\\", "/")).name.strip()
    return candidate or fallback


def _ensure_public_ip(raw_ip: str, hostname: str) -> None:
    """Reject non-global IP addresses (loopback, private, link-local, reserved)."""
    ip = ipaddress.ip_address(raw_ip)
    if not ip.is_global:
        raise PdfFetchError(
            f"Access to non-public IP address for host {hostname!r} is forbidden.",
            status_code=400,
        )


class PdfFetcher:
    """Validated streaming HTTP/HTTPS and allowlisted local-root PDF reader."""

    def __init__(
        self,
        max_size_mb: int = 50,
        timeout: float = 60.0,
        allowed_hosts: Sequence[str] = (),
        allow_private_network: bool = True,
        max_redirects: int = 3,
        local_root: Path | str | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.max_size_mb = max_size_mb
        self.max_bytes = max_size_mb * 1024 * 1024
        self.timeout = timeout
        self.allowed_hosts = frozenset(h.strip().lower() for h in allowed_hosts if h.strip())
        self.allow_private_network = allow_private_network
        self.max_redirects = max_redirects
        self.local_root = Path(local_root).expanduser() if local_root else None
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
        )

    def close(self) -> None:
        """Close the underlying httpx.Client if owned by this fetcher."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> PdfFetcher:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _validate_url(self, raw_url: str) -> str:
        url = raw_url.strip()
        if not url:
            raise PdfFetchError("PDF URL must not be empty.", status_code=400)

        try:
            parsed = urlsplit(url)
        except ValueError as exc:
            raise PdfFetchError(f"Invalid PDF URL {url!r}: {exc}", status_code=400) from exc

        scheme = parsed.scheme.lower()
        if scheme not in _ALLOWED_SCHEMES:
            raise PdfFetchError(
                f"Unsupported URL scheme {parsed.scheme!r}; only http and https are allowed.",
                status_code=400,
            )

        hostname = (parsed.hostname or "").strip().lower()
        if not hostname:
            raise PdfFetchError(f"Invalid PDF URL {url!r}: missing hostname.", status_code=400)

        if self.allowed_hosts and hostname not in self.allowed_hosts:
            raise PdfFetchError(
                f"PDF host {hostname!r} is not in PDF_ALLOWED_HOSTS.",
                status_code=400,
            )

        if not self.allow_private_network:
            self._validate_public_host(hostname, parsed.port or (443 if scheme == "https" else 80))

        return url

    def _validate_public_host(self, hostname: str, port: int) -> None:
        try:
            _ensure_public_ip(hostname, hostname)
            return
        except ValueError:
            pass

        try:
            addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise PdfFetchError(
                f"Failed to resolve PDF host {hostname!r}: {exc}",
                status_code=502,
            ) from exc

        resolved_ips = {info[4][0] for info in addr_infos if info[4]}
        if not resolved_ips:
            raise PdfFetchError(
                f"No IP addresses resolved for PDF host {hostname!r}.",
                status_code=502,
            )
        for raw_ip in resolved_ips:
            _ensure_public_ip(raw_ip.split("%", 1)[0], hostname)

    def _fetch_local_bytes(self, raw_path: str) -> bytes:
        if self.local_root is None:
            raise PdfFetchError(
                "Local paths are disabled; configure PDF_LOCAL_ROOT or provide an http(s) URL.",
                status_code=400,
            )

        root = self.local_root.resolve()
        if not root.is_dir():
            raise PdfFetchError(
                f"Configured PDF_LOCAL_ROOT does not exist: {self.local_root}",
                status_code=500,
            )

        candidate = (root / Path(raw_path)).resolve()
        if not candidate.is_relative_to(root):
            raise PdfFetchError(
                "Local file path is outside PDF_LOCAL_ROOT.",
                status_code=400,
            )

        if not candidate.is_file():
            raise PdfFetchError(
                f"Local file not found: {raw_path!r}",
                status_code=404,
            )

        size = candidate.stat().st_size
        if size == 0:
            raise PdfFetchError("Local file is empty.", status_code=400)
        if size > self.max_bytes:
            raise PdfFetchError(
                f"File exceeds {self.max_size_mb} MB limit.",
                status_code=413,
            )
        return candidate.read_bytes()

    def _fetch_http_bytes(self, url: str) -> bytes:
        current_url = self._validate_url(url)

        for hop in range(self.max_redirects + 1):
            try:
                with self._client.stream(
                    "GET",
                    current_url,
                    follow_redirects=False,
                ) as response:
                    if response.status_code in _REDIRECT_STATUSES:
                        if hop >= self.max_redirects:
                            raise PdfFetchError(
                                f"Too many redirects while fetching PDF ({self.max_redirects} max).",
                                status_code=502,
                            )
                        location = response.headers.get("location", "").strip()
                        if not location:
                            raise PdfFetchError(
                                f"Redirect response ({response.status_code}) missing Location header.",
                                status_code=502,
                            )
                        current_url = self._validate_url(urljoin(current_url, location))
                        continue

                    if response.status_code >= 400:
                        raise PdfFetchError(
                            f"Failed to fetch PDF from {current_url!r}: upstream returned HTTP {response.status_code}.",
                            status_code=502,
                        )

                    content_length = response.headers.get("content-length")
                    if content_length is not None:
                        try:
                            declared_size = int(content_length.strip())
                        except ValueError:
                            declared_size = -1
                        if declared_size > self.max_bytes:
                            raise PdfFetchError(
                                f"PDF file exceeds {self.max_size_mb} MB limit.",
                                status_code=413,
                            )

                    buf = bytearray()
                    for chunk in response.iter_bytes(chunk_size=_CHUNK_SIZE):
                        buf.extend(chunk)
                        if len(buf) > self.max_bytes:
                            raise PdfFetchError(
                                f"PDF file exceeds {self.max_size_mb} MB limit.",
                                status_code=413,
                            )

                    if not buf:
                        raise PdfFetchError("Fetched PDF file is empty.", status_code=400)
                    return bytes(buf)
            except PdfFetchError:
                raise
            except httpx.TimeoutException as exc:
                raise PdfFetchError(
                    f"Timed out fetching PDF from {current_url!r}: {exc}",
                    status_code=504,
                ) from exc
            except httpx.HTTPError as exc:
                raise PdfFetchError(
                    f"Failed to fetch PDF from {current_url!r}: {exc}",
                    status_code=502,
                ) from exc

        raise PdfFetchError("Exceeded maximum redirect hops while fetching PDF.", status_code=502)

    def _fetch_bytes(self, url: str) -> bytes:
        """Read raw bytes from an http(s) URL or allowlisted PDF_LOCAL_ROOT path."""
        ref = url.strip()
        if not ref:
            raise PdfFetchError("File URL or path must not be empty.", status_code=400)

        if ref.lower().startswith(("http://", "https://")):
            return self._fetch_http_bytes(ref)

        if _URI_SCHEME_RE.match(ref):
            scheme = ref.split("://", 1)[0]
            raise PdfFetchError(
                f"Unsupported URL scheme {scheme!r}; only http and https are allowed.",
                status_code=400,
            )

        return self._fetch_local_bytes(ref)

    def fetch_pdf(self, url: str) -> bytes:
        """Read PDF bytes from an http(s) URL or allowlisted PDF_LOCAL_ROOT path."""
        return self._fetch_bytes(url)

    def fetch_json(self, url: str) -> Any:
        """Read and UTF-8 decode a JSON file from an http(s) URL or allowlisted PDF_LOCAL_ROOT path."""
        raw = self._fetch_bytes(url)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PdfFetchError(f"Invalid JSON template: {exc}", status_code=400) from exc
