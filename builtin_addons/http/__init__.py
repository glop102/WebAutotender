from base64 import b64encode
from datetime import datetime
import asyncio
import urllib.error

from pipeline_backend import *
from pipeline_backend.commands_builtin import yield_for_seconds
from pipeline_backend.utils import HttpThrottled, http_open, human_readable_filesize


def _request_headers(request_info: Dictionary) -> dict[str, str]:
    """The per-request extras pulled out of a requestInfo dictionary. The headers
    every outbound request carries are added by pipeline_backend.utils."""
    headers: dict[str, str] = {}
    if "headers" in request_info.value:
        raw_headers = request_info.value["headers"]
        if isinstance(raw_headers, Dictionary):
            for key, value in raw_headers.value.items():
                headers[str(key)] = str(value.value if isinstance(value, WorkVariable) else value)
    if "cookie" in request_info.value:
        headers["Cookie"] = request_info.value["cookie"].value
    if "Cookie" in request_info.value:
        headers["Cookie"] = request_info.value["Cookie"].value
    if "referer" in request_info.value:
        headers["Referer"] = request_info.value["referer"].value
    if "Referer" in request_info.value:
        headers["Referer"] = request_info.value["Referer"].value
    if "username" in request_info.value and "password" in request_info.value:
        credentials = f"{request_info.value['username'].value}:{request_info.value['password'].value}"
        headers["Authorization"] = "Basic " + b64encode(credentials.encode()).decode()
    return headers


def _stream_response_to_file(instance: Instance, response, url: str, localpath: str) -> CommandReturnStatus:
    """Copy an already-open response body to disk, logging progress. Blocking, so
    it runs in a thread - the rate limit slot has already been given up by now."""
    try:
        status = getattr(response, "status", 200)
        if status < 200 or status >= 300:
            instance.log_line(f"Error: HTTP download returned status {status} for '{url}'")
            return CommandReturnStatus.Error

        filesize = int(response.headers.get("Content-Length", "0") or 0)
        instance.log_line(f"Downloading '{url}'\nto '{localpath}'")
        if filesize:
            instance.log_line(f"    {human_readable_filesize(filesize)}")

        starting_time = datetime.now()
        bytesdone = 0
        next_progress = 0.1
        last_time = starting_time
        last_bytes = 0
        with open(localpath, "wb") as outfile:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                outfile.write(chunk)
                bytesdone += len(chunk)
                if filesize and bytesdone / filesize >= next_progress:
                    now = datetime.now()
                    elapsed = (now - last_time).total_seconds()
                    bytespersecond = int((bytesdone - last_bytes) / elapsed) if elapsed > 0 else 0
                    instance.log_line(
                        f"    {bytesdone / filesize * 100:3.1f}% : "
                        f"{human_readable_filesize(bytesdone)} @ {human_readable_filesize(bytespersecond)}/s"
                    )
                    next_progress = (int(bytesdone / filesize * 10) + 1) / 10.0
                    last_time = now
                    last_bytes = bytesdone

        ending_time = datetime.now()
        elapsed = (ending_time - starting_time).total_seconds()
        bytespersecond = int(bytesdone / elapsed) if elapsed > 0 else 0
        instance.log_line(f"    {human_readable_filesize(bytespersecond)}/s")
    except Exception as e:
        instance.log_line(f"Error: Unable to download '{url}' to '{localpath}': {e}")
        return CommandReturnStatus.Error
    return CommandReturnStatus.Success


async def _download_file(instance: Instance, request_info: Dictionary, url: str, localpath: str) -> CommandReturnStatus:
    try:
        response = await http_open(url, _request_headers(request_info))
    except HttpThrottled:
        raise
    except urllib.error.HTTPError as e:
        instance.log_line(f"Error: HTTP download returned status {e.code} for '{url}': {e.reason}")
        return CommandReturnStatus.Error
    except Exception as e:
        instance.log_line(f"Error: Unable to download '{url}' to '{localpath}': {e}")
        return CommandReturnStatus.Error

    try:
        return await asyncio.to_thread(_stream_response_to_file, instance, response, url, localpath)
    finally:
        response.close()


@Commands.register_command(category="HTTP")
async def http_download_file(instance: Instance, requestInfo: Dictionary, url: String, localpath: String) -> CommandReturnStatus:
    """Download a single file from an HTTP/HTTPS URL, following redirects and logging progress. Requests to one host are spaced out, and a host that asks us to slow down makes the instance yield and retry the download later.
  requestInfo: Dictionary with optional cookie/Cookie, referer/Referer, username/password, or headers Dictionary.
  url: HTTP/HTTPS URL to download.
  localpath: Local path where the file will be saved."""
    try:
        return await _download_file(instance, requestInfo, url.value, localpath.value)
    except HttpThrottled as e:
        instance.log_line(str(e))
        yield_for_seconds(instance, Float(e.retry_after))
        return CommandReturnStatus.Yield | CommandReturnStatus.Keep_Position
