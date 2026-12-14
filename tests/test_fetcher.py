import httpx
import pytest

from pdf_extractor.fetcher import PdfFetcher, PdfFetchError, derive_filename


def test_derive_filename_handles_urls_local_paths_and_fallback():
    assert (
        derive_filename(
            "https://files.example.com/docs/6.1%E5%B7%A5%E5%8F%AF%E6%89%B9%E5%A4%8D.pdf?token=abc"
        )
        == "6.1工可批复.pdf"
    )
    assert derive_filename(r"D:\shared\docs\24.监理发项目开工令.pdf") == "24.监理发项目开工令.pdf"
    assert derive_filename("subdir/3.pdf") == "3.pdf"
    assert derive_filename("https://files.example.com/", fallback="fallback.pdf") == "fallback.pdf"


def test_fetch_pdf_streams_valid_bytes():
    expected = b"%PDF-1.4\nhello\n%%EOF\n"
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"Content-Length": str(len(expected))},
            content=expected,
        )
    )
    with httpx.Client(transport=transport) as http_client:
        fetcher = PdfFetcher(max_size_mb=1, http_client=http_client)
        assert fetcher.fetch_pdf("https://files.example.com/a.pdf") == expected


def test_fetch_pdf_rejects_disallowed_scheme_and_host():
    fetcher = PdfFetcher(allowed_hosts=("files.example.com",))

    with pytest.raises(PdfFetchError) as scheme_err:
        fetcher.fetch_pdf("file:///etc/passwd")
    assert scheme_err.value.status_code == 400

    with pytest.raises(PdfFetchError) as host_err:
        fetcher.fetch_pdf("https://evil.example.org/a.pdf")
    assert host_err.value.status_code == 400


def test_fetch_pdf_blocks_private_network_when_disabled(monkeypatch):
    fetcher = PdfFetcher(allow_private_network=False)

    with pytest.raises(PdfFetchError) as loopback_err:
        fetcher.fetch_pdf("http://127.0.0.1:8000/secret.pdf")
    assert loopback_err.value.status_code == 400

    with pytest.raises(PdfFetchError) as metadata_err:
        fetcher.fetch_pdf("http://169.254.169.254/latest/meta-data/")
    assert metadata_err.value.status_code == 400

    monkeypatch.setattr(
        "pdf_extractor.fetcher.socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("10.0.0.5", 80))],
    )
    with pytest.raises(PdfFetchError) as dns_private_err:
        fetcher.fetch_pdf("https://internal.corp/doc.pdf")
    assert dns_private_err.value.status_code == 400


def test_fetch_pdf_validates_redirects_and_max_hops():
    pdf_bytes = b"%PDF-1.4\nok\n%%EOF\n"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "files.example.com" and request.url.path == "/redirect-ok":
            return httpx.Response(302, headers={"Location": "https://cdn.example.com/final.pdf"})
        if request.url.host == "files.example.com" and request.url.path == "/redirect-bad":
            return httpx.Response(302, headers={"Location": "https://evil.example.org/steal.pdf"})
        if request.url.host == "files.example.com" and request.url.path == "/loop":
            return httpx.Response(302, headers={"Location": "https://files.example.com/loop"})
        return httpx.Response(200, content=pdf_bytes)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as http_client:
        fetcher = PdfFetcher(
            allowed_hosts=("files.example.com", "cdn.example.com"),
            max_redirects=2,
            http_client=http_client,
        )
        assert fetcher.fetch_pdf("https://files.example.com/redirect-ok") == pdf_bytes

        with pytest.raises(PdfFetchError) as bad_target:
            fetcher.fetch_pdf("https://files.example.com/redirect-bad")
        assert bad_target.value.status_code == 400

        with pytest.raises(PdfFetchError) as too_many:
            fetcher.fetch_pdf("https://files.example.com/loop")
        assert too_many.value.status_code == 502


def test_fetch_pdf_enforces_size_limit_empty_status_and_timeout():
    too_big = b"0" * (1024 * 1024 + 5)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/header-too-big.pdf":
            return httpx.Response(200, headers={"Content-Length": str(len(too_big))}, content=b"x")
        if path == "/stream-too-big.pdf":
            return httpx.Response(200, content=too_big)
        if path == "/empty.pdf":
            return httpx.Response(200, content=b"")
        if path == "/missing.pdf":
            return httpx.Response(404, text="not found")
        if path == "/timeout.pdf":
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, content=b"%PDF-1.4\n%%EOF\n")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as http_client:
        fetcher = PdfFetcher(max_size_mb=1, http_client=http_client)

        with pytest.raises(PdfFetchError) as header_err:
            fetcher.fetch_pdf("https://files.example.com/header-too-big.pdf")
        assert header_err.value.status_code == 413

        with pytest.raises(PdfFetchError) as stream_err:
            fetcher.fetch_pdf("https://files.example.com/stream-too-big.pdf")
        assert stream_err.value.status_code == 413

        with pytest.raises(PdfFetchError) as empty_err:
            fetcher.fetch_pdf("https://files.example.com/empty.pdf")
        assert empty_err.value.status_code == 400

        with pytest.raises(PdfFetchError) as missing_err:
            fetcher.fetch_pdf("https://files.example.com/missing.pdf")
        assert missing_err.value.status_code == 502

        with pytest.raises(PdfFetchError) as timeout_err:
            fetcher.fetch_pdf("https://files.example.com/timeout.pdf")
        assert timeout_err.value.status_code == 504


def test_fetch_pdf_local_root_reads_valid_files_and_blocks_traversal(tmp_path):
    shared_root = tmp_path / "shared"
    nested_dir = shared_root / "sub"
    nested_dir.mkdir(parents=True)
    outside_file = tmp_path / "secret.pdf"
    outside_file.write_bytes(b"%PDF-1.4\noutside\n%%EOF\n")

    valid_pdf = nested_dir / "doc.pdf"
    valid_bytes = b"%PDF-1.4\nlocal\n%%EOF\n"
    valid_pdf.write_bytes(valid_bytes)

    empty_pdf = shared_root / "empty.pdf"
    empty_pdf.write_bytes(b"")

    big_pdf = shared_root / "big.pdf"
    big_pdf.write_bytes(b"0" * (1024 * 1024 + 5))

    disabled_fetcher = PdfFetcher(local_root=None)
    with pytest.raises(PdfFetchError) as disabled_err:
        disabled_fetcher.fetch_pdf("sub/doc.pdf")
    assert disabled_err.value.status_code == 400

    fetcher = PdfFetcher(max_size_mb=1, local_root=shared_root)
    assert fetcher.fetch_pdf("sub/doc.pdf") == valid_bytes
    assert fetcher.fetch_pdf(str(valid_pdf)) == valid_bytes

    for bad_ref in ("../secret.pdf", str(outside_file), "file:///etc/passwd"):
        with pytest.raises(PdfFetchError) as bad_err:
            fetcher.fetch_pdf(bad_ref)
        assert bad_err.value.status_code == 400

    with pytest.raises(PdfFetchError) as missing_err:
        fetcher.fetch_pdf("missing.pdf")
    assert missing_err.value.status_code == 404

    with pytest.raises(PdfFetchError) as empty_err:
        fetcher.fetch_pdf("empty.pdf")
    assert empty_err.value.status_code == 400

    with pytest.raises(PdfFetchError) as big_err:
        fetcher.fetch_pdf("big.pdf")
    assert big_err.value.status_code == 413

    missing_root_fetcher = PdfFetcher(local_root=tmp_path / "nonexistent")
    with pytest.raises(PdfFetchError) as root_err:
        missing_root_fetcher.fetch_pdf("doc.pdf")
    assert root_err.value.status_code == 500


def test_fetch_json_supports_http_and_local_root_with_validation(tmp_path):
    shared_root = tmp_path / "shared"
    shared_root.mkdir()
    outside_json = tmp_path / "secret.json"
    outside_json.write_text('{"title": "secret"}', encoding="utf-8")

    local_tpl = shared_root / "tpl.json"
    local_tpl.write_text('{"title": "用地", "fields": []}', encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/valid.json":
            return httpx.Response(200, json={"title": "远程模板", "fields": []})
        if request.url.path == "/invalid.json":
            return httpx.Response(200, content=b"{not-json")
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        fetcher = PdfFetcher(local_root=shared_root, http_client=http_client)
        assert fetcher.fetch_json("https://files.example.com/valid.json") == {
            "title": "远程模板",
            "fields": [],
        }
        assert fetcher.fetch_json("tpl.json") == {"title": "用地", "fields": []}

        with pytest.raises(PdfFetchError) as bad_json:
            fetcher.fetch_json("https://files.example.com/invalid.json")
        assert bad_json.value.status_code == 400

        with pytest.raises(PdfFetchError) as traversal_err:
            fetcher.fetch_json("../secret.json")
        assert traversal_err.value.status_code == 400

        with pytest.raises(PdfFetchError) as missing_err:
            fetcher.fetch_json("missing.json")
        assert missing_err.value.status_code == 404
