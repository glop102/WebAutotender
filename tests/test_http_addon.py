from datetime import datetime, timedelta
from io import BytesIO
import urllib.error

from builtin_addons.http import http_download_file
from pipeline_backend.commands import CommandReturnStatus
from pipeline_backend.instances import Instance
from pipeline_backend.manager import PipelineManager
from pipeline_backend.variables import Dictionary, String


class FakeResponse:
    status = 200

    def __init__(self, data: bytes):
        self._data = BytesIO(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self, size=-1):
        return self._data.read(size)

    def close(self):
        self.closed = True


def make_instance():
    return Instance(PipelineManager().ctx)


async def test_http_download_file_writes_response_and_sends_cookie(monkeypatch, tmp_path):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse(b"downloaded data")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    localpath = tmp_path / "download.bin"

    result = await http_download_file(
        make_instance(),
        Dictionary({"cookie": String("_UserID=1; _SessionID=abc"), "referer": String("https://rtorrent.example/")}),
        String("https://rtorrent.example/download/files/file.mkv"),
        String(str(localpath)),
    )

    assert result == CommandReturnStatus.Success
    assert localpath.read_bytes() == b"downloaded data"
    assert captured["timeout"] == 30
    assert captured["request"].get_header("Cookie") == "_UserID=1; _SessionID=abc"
    assert captured["request"].get_header("Referer") == "https://rtorrent.example/"


async def test_http_download_file_yields_when_the_host_throttles_us(monkeypatch, tmp_path):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 429, "Too Many Requests", {"Retry-After": "90"}, None
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    instance = make_instance()
    before = datetime.now()

    result = await http_download_file(
        instance,
        Dictionary({}),
        String("https://throttled.example/download/files/file.mkv"),
        String(str(tmp_path / "download.bin")),
    )

    # A throttle is a delay rather than a failure - the instance sleeps for as long
    # as the host asked and comes back to the same step.
    assert result == CommandReturnStatus.Yield | CommandReturnStatus.Keep_Position
    assert instance.next_processing_time >= before + timedelta(seconds=89)
    assert not (tmp_path / "download.bin").exists()


async def test_http_download_file_errors_on_a_non_throttling_http_error(monkeypatch, tmp_path):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    result = await http_download_file(
        make_instance(),
        Dictionary({}),
        String("https://missing.example/download/files/file.mkv"),
        String(str(tmp_path / "download.bin")),
    )

    assert result == CommandReturnStatus.Error
