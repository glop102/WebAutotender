"""Helpers shared between the framework and the addons.

Nothing here is re-exported by `from pipeline_backend import *` - import it explicitly
as `from pipeline_backend.utils import ...` so what an addon depends on stays visible.
"""
import asyncio
import email.utils
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from .variables import Integer, Float

# How far off a whole number an arithmetic result may land and still count as one.
INTEGER_EPSILON = 1e-9

_FILESIZE_SUFFIXES = ["B", "KB", "MB", "GB", "TB", "ExB"]


def numeric_type_rounding_check(value: int | float) -> Integer | Float:
    """Wrap a raw arithmetic result in whichever numeric type actually fits it."""
    if isinstance(value, int):
        return Integer(value)
    if not math.isfinite(value):
        # inf and nan have no nearest integer to round to
        return Float(value)
    nearest = round(value)
    if math.isclose(value, nearest, rel_tol=INTEGER_EPSILON, abs_tol=INTEGER_EPSILON):
        return Integer(nearest)
    return Float(value)


def human_readable_filesize(size: int | float) -> str:
    """Format a byte count for a log line, e.g. 1500000 -> '1.50 MB'."""
    size = float(size)
    divcount = 0
    while size > 1000 and divcount < len(_FILESIZE_SUFFIXES) - 1:
        size /= 1000
        divcount += 1
    return f"{size:.2f} {_FILESIZE_SUFFIXES[divcount]}"


# ── Outbound HTTP ─────────────────────────────────────────────────────────────

USER_AGENT = "WebAutotender/1.0"

# Requests to one host are issued one at a time, this far apart. Instances that
# come due together would otherwise all hit the same site in the same second,
# which is a good way to collect a 429.
HOST_REQUEST_INTERVAL = 2.0

# Statuses that mean "you are asking too often" rather than "this is broken".
THROTTLE_STATUSES = (429, 503)

# Used when a host throttles us without saying for how long, and as the ceiling
# on a host that asks for an unreasonably long wait.
DEFAULT_RETRY_AFTER = 60.0
MAXIMUM_RETRY_AFTER = 3600.0


class HttpThrottled(Exception):
    """A host asked us to slow down, and how long it wants us to wait for.

    Commands should catch this and yield for `retry_after` seconds keeping their
    position, rather than letting the instance fall into an error state - being
    throttled is a delay, not a failure."""

    def __init__(self, url: str, status: int, retry_after: float):
        super().__init__(f"HTTP {status} from '{url}' - waiting {retry_after:.0f}s before trying again")
        self.url = url
        self.status = status
        self.retry_after = retry_after


class _HostGate:
    """The lock and last-request time for a single hostname."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.last_request = 0.0


_host_gates: dict[str, _HostGate] = {}


def _get_host_gate(host: str) -> _HostGate:
    if host not in _host_gates:
        _host_gates[host] = _HostGate()
    return _host_gates[host]


@asynccontextmanager
async def host_request_slot(url: str):
    """Wait for this host's turn, then hold it for the body of the `with`.

    Only wrap the *start* of a request in this - opening the connection and
    reading the headers. Streaming a large body inside the slot would leave every
    other request to that host queued behind the download."""
    gate = _get_host_gate(urllib.parse.urlsplit(url).hostname or "")
    async with gate.lock:
        waiting_for = HOST_REQUEST_INTERVAL - (time.monotonic() - gate.last_request)
        if waiting_for > 0:
            await asyncio.sleep(waiting_for)
        gate.last_request = time.monotonic()
        yield


def http_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The headers every outbound request carries, with `extra` layered on top."""
    headers = {
        "Accept-Encoding": "identity",
        "User-Agent": USER_AGENT,
    }
    if extra:
        headers.update(extra)
    return headers


def retry_after_seconds(error: urllib.error.HTTPError) -> float:
    """How long a throttling response wants us to wait, as a sane number of seconds.

    Retry-After comes as either a second count or an HTTP date, and is missing
    often enough that a default matters more than the parsing does."""
    raw = error.headers.get("Retry-After") if error.headers else None
    if not raw:
        return DEFAULT_RETRY_AFTER

    seconds = None
    try:
        seconds = float(raw)
    except ValueError:
        try:
            retry_at = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return DEFAULT_RETRY_AFTER
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()

    if not math.isfinite(seconds) or seconds <= 0:
        return DEFAULT_RETRY_AFTER
    return min(seconds, MAXIMUM_RETRY_AFTER)


async def http_open(url: str, headers: dict[str, str] | None = None, timeout: float = 30):
    """Start a GET once this host's rate limit allows it, and hand back the open response.

    The caller owns the response and must close it. Raises HttpThrottled if the
    host is rate limiting us, and the usual urllib errors otherwise."""
    request = urllib.request.Request(url, headers=http_headers(headers))
    async with host_request_slot(url):
        try:
            return await asyncio.to_thread(urllib.request.urlopen, request, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in THROTTLE_STATUSES:
                raise HttpThrottled(url, e.code, retry_after_seconds(e)) from e
            raise


async def http_get_bytes(url: str, headers: dict[str, str] | None = None, timeout: float = 30) -> bytes:
    """Fetch a whole response body. For anything large, use http_open and stream it."""
    response = await http_open(url, headers, timeout)
    try:
        return await asyncio.to_thread(response.read)
    finally:
        response.close()
