import asyncio
from pathlib import PurePath

import asyncssh
import importlib
import pytest

import builtin_addons.ssh as ssh_addon
from pipeline_backend.commands import CommandReturnStatus
from pipeline_backend.variables import Dictionary, String
from pipeline_backend.workflows import Workflow


@pytest.fixture
def workflow(mgr):
    wf = Workflow(mgr.ctx)
    wf.uuid = "wf-ssh-test"
    wf.name = "SSH Test"
    mgr.ctx.workflows[wf.uuid] = wf
    return wf


@pytest.fixture
def server_info():
    return Dictionary({
        "URL": String("example.invalid"),
        "username": String("someone"),
        "password": String("hunter2"),
    })


class _FakeConnection:
    def close(self):
        pass


@pytest.fixture
def captured_scp(monkeypatch):
    """Stand in for the network: hand the commands a connection that does nothing and
    record the arguments they hand to asyncssh.scp."""
    calls = []

    async def fake_connect(*args, **kwargs):
        return _FakeConnection()

    async def fake_scp(srcpaths, dstpath, **kwargs):
        calls.append((srcpaths, dstpath, kwargs))

    monkeypatch.setattr(ssh_addon.asyncssh, "connect", fake_connect)
    monkeypatch.setattr(ssh_addon.asyncssh, "scp", fake_scp)
    return calls


class TestScpDestinationIsNotParsedAsAHost:
    """asyncssh reads a plain string destination as scp's own "host:path" syntax, so a
    local path holding a colon would be split and the leading half dialled as a hostname.
    Handing it a PurePath instead keeps it a local path."""

    COLON_PATH = "/media/Star Trek: The Next Generation/Season 1/ep.mkv"

    async def test_file_destination_is_a_purepath(self, workflow, server_info, captured_scp, tmp_path):
        target = tmp_path / "ep.mkv"
        target.write_bytes(b"x")
        inst = workflow.spawn_instance()
        result = await ssh_addon.scp_download_file(
            inst, server_info, String("/remote/ep.mkv"), String(str(target))
        )
        assert result == CommandReturnStatus.Success
        _, dstpath, _ = captured_scp[0]
        assert isinstance(dstpath, PurePath)

    async def test_folder_destination_is_a_purepath(self, workflow, server_info, captured_scp):
        inst = workflow.spawn_instance()
        result = await ssh_addon.scp_download_folder(
            inst, server_info, String("/remote/dir"), String(self.COLON_PATH)
        )
        assert result == CommandReturnStatus.Success
        _, dstpath, _ = captured_scp[0]
        assert isinstance(dstpath, PurePath)

    async def test_a_colon_in_the_local_path_survives_intact(self, workflow, server_info, captured_scp):
        inst = workflow.spawn_instance()
        await ssh_addon.scp_download_folder(
            inst, server_info, String("/remote/dir"), String(self.COLON_PATH)
        )
        _, dstpath, _ = captured_scp[0]
        assert str(dstpath) == self.COLON_PATH

    async def test_asyncssh_reads_the_destination_as_local(self, workflow, server_info, captured_scp):
        # Pin the actual asyncssh behaviour we are relying on rather than just our own
        # call shape - a str here would come back with a connection to open, a PurePath
        # must not.
        inst = workflow.spawn_instance()
        await ssh_addon.scp_download_folder(
            inst, server_info, String("/remote/dir"), String(self.COLON_PATH)
        )
        _, dstpath, _ = captured_scp[0]

        scp_module = importlib.import_module("asyncssh.scp")
        conn, path, _ = await scp_module._parse_path(dstpath)
        assert conn is None
        assert str(path) == self.COLON_PATH
