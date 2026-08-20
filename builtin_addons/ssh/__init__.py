import asyncio
from contextlib import asynccontextmanager
from functools import partial
import os
import shlex
from pathlib import PurePath

from pipeline_backend import *
from pipeline_backend.commands_builtin import *
from pipeline_backend.utils import human_readable_filesize
import asyncssh
from datetime import datetime

"""
We assume that the account information that we need is passed in as a Dictionary.
This should have the following variables inside of it:
 - "URL" -> String
 - "username" -> String
 - "password" or "ssh key" of "ssh key filepath"-> String
    - password is a raw password, ssh key is the contents of a private key file (PEM format), and the filepath is a tring filepath to look read the key from
"""

@asynccontextmanager
async def open_ssh_pipe(instance: Instance, serverInfo: Dictionary):
    valid = True
    if "URL" not in serverInfo.value:
        instance.log_line("There is no 'URL' in the serverInfo")
        valid = False
    if "username" not in serverInfo.value:
        instance.log_line("There is no 'username' in the serverInfo")
        valid = False
    if "password" not in serverInfo.value and "ssh key" not in serverInfo.value and "ssh key filepath" not in serverInfo.value:
        instance.log_line("There is no 'password' or 'ssh key' or 'ssh key filepath' in the serverInfo")
        valid = False
    if not valid:
        yield None
        return

    # prioritize using an ssh key if both that and a password has been specified
    if "ssh key filepath" in serverInfo.value:
        connection = await asyncssh.connect(
            serverInfo.value["URL"].value,
            username=serverInfo.value["username"].value,
            client_keys=[serverInfo.value["ssh key filepath"].value]
        )
    elif "ssh key" in serverInfo.value:
        keyfile = parse_ssh_private_key(serverInfo.value["ssh key"].value)
        connection = await asyncssh.connect(
            serverInfo.value["URL"].value,
            username=serverInfo.value["username"].value,
            client_keys=[keyfile]
        )
    else:
        connection = await asyncssh.connect(
            serverInfo.value["URL"].value,
            username=serverInfo.value["username"].value,
            password=serverInfo.value["password"].value,
        )
    try:
        yield connection
    finally:
        connection.close()

def parse_ssh_private_key(key:str)->asyncssh.SSHKey:
    # Due to the nature of the web interface input, it strips all the newlines.
    # As such we need to pull the openssh header and footer out of the data stream before handing it asyncssh to parse
    # eg -----BEGIN OPENSSH PRIVATE KEY----- needs to be on a line by itself
    # key = key.replace(" ","")
    wrapper = "-----"
    header_end = key.find(wrapper,len(wrapper))+len(wrapper)
    footer_start = key.find(wrapper,header_end+len(wrapper))
    key = key[:footer_start] + "\n" + key[footer_start:]
    key = key[:header_end] + "\n" + key[header_end:]
    return asyncssh.import_private_key(key)

def file_download_progress_callback(instance:Instance,print_thresholds:dict,sourcepath:bytes,destpath:bytes,bytesdone:int,bytestotal:int):
    # print(f"\033[K\r{sourcepath.decode() } - {bytesdone}/{bytestotal}", end="\r", flush=True)
    if bytestotal == 0:
        return
    if destpath not in print_thresholds:
        print_thresholds[destpath] = {"next": 0.1, "last_time": datetime.now(), "last_bytes": 0}
    entry = print_thresholds[destpath]
    download_ratio = bytesdone / bytestotal
    if download_ratio >= entry["next"]:
        now = datetime.now()
        elapsed = (now - entry["last_time"]).total_seconds()
        bytespersecond = int((bytesdone - entry["last_bytes"]) / elapsed) if elapsed > 0 else 0
        instance.log_line(f"    {download_ratio*100:3.1f}% : {human_readable_filesize(bytesdone)} @ {human_readable_filesize(bytespersecond)}/s")
        entry["next"] = (int(download_ratio*10)+1)/10.0
        entry["last_time"] = now
        entry["last_bytes"] = bytesdone

@Commands.register_command(category="SSH/SFTP")
async def sftp_delete_file(instance: Instance, serverInfo: Dictionary, remotepath: String) -> CommandReturnStatus:
    """Delete a single file on a remote server over SFTP. Errors if the path does not exist or is a directory.
  serverInfo: Dictionary with keys URL, username, and one of password / ssh key / ssh key filepath.
  remotepath: Absolute path to the file on the remote server to delete."""
    async with open_ssh_pipe(instance, serverInfo) as connection:
        if not connection:
            return CommandReturnStatus.Error
        sftp: asyncssh.SFTPClient = await connection.start_sftp_client()
        try:
            await sftp.remove(remotepath.value)
        except asyncssh.SFTPError as e:
            instance.log_line(f"Error: Unable to delete remote file '{remotepath.value}': {e}")
            return CommandReturnStatus.Error
    return CommandReturnStatus.Success

@Commands.register_command(category="SSH/SFTP")
async def sftp_delete_folder(instance: Instance, serverInfo: Dictionary, remotepath: String) -> CommandReturnStatus:
    """Recursively delete a folder and all its contents on a remote server over SFTP.
  serverInfo: Dictionary with keys URL, username, and one of password / ssh key / ssh key filepath.
  remotepath: Absolute path to the folder on the remote server to delete."""
    async with open_ssh_pipe(instance, serverInfo) as connection:
        if not connection:
            return CommandReturnStatus.Error
        sftp: asyncssh.SFTPClient = await connection.start_sftp_client()
        try:
            await sftp.rmtree(remotepath.value)
        except asyncssh.SFTPError as e:
            instance.log_line(f"Error: Unable to delete remote folder '{remotepath.value}': {e}")
            return CommandReturnStatus.Error
    return CommandReturnStatus.Success

@Commands.register_command(category="SSH/SFTP")
async def sftp_list_directory(instance: Instance, serverInfo: Dictionary, directory: String, outputVarname: VariablePath) -> CommandReturnStatus:
    """List the contents of a remote directory over SFTP and store the names as a StringList.
  serverInfo: Dictionary with keys URL, username, and one of password / ssh key / ssh key filepath.
  directory: Absolute path to the remote directory to list.
  outputVarname: Name of the variable to store the StringList of entry names in."""
    async with open_ssh_pipe(instance, serverInfo) as connection:
        if not connection:
            return CommandReturnStatus.Error
        sftp:asyncssh.SFTPClient = await connection.start_sftp_client()
        entries = await sftp.listdir(directory.value)
        instance[outputVarname] = StringList(entries)
    return CommandReturnStatus.Success

@Commands.register_command(category="SSH/SFTP")
async def sftp_download_file(instance: Instance, serverInfo: Dictionary, remotepath: String, localpath: String) -> CommandReturnStatus:
    """Download a single file from a remote server using SFTP, with progress logging.
  serverInfo: Dictionary with keys URL, username, and one of password / ssh key / ssh key filepath.
  remotepath: Absolute path to the file on the remote server.
  localpath: Local path where the file will be saved."""
    async with open_ssh_pipe(instance, serverInfo) as connection:
        if not connection:
            return CommandReturnStatus.Error
        sftp:asyncssh.SFTPClient = await connection.start_sftp_client()
        if not await sftp.exists(remotepath.value):
            instance.log_line(f"Unable to find remote file '{remotepath.value}'")
            return CommandReturnStatus.Error
        filesize = await sftp.getsize(remotepath.value)

        instance.log_line(f"Downloading '{remotepath.value}'\nto '{localpath.value}'")
        instance.log_line(f"    {human_readable_filesize(filesize)}")

        starting_time = datetime.now()
        await sftp.get(
            remotepath.value,
            localpath.value,
            recurse=False,
            progress_handler=partial(file_download_progress_callback,instance,dict()),
        )
        ending_time = datetime.now()
        bytespersecond = filesize//(ending_time - starting_time).total_seconds()
        instance.log_line(f"    {human_readable_filesize(bytespersecond)}/s")
    return CommandReturnStatus.Success

@Commands.register_command(category="SSH/SFTP")
async def scp_download_folder(instance: Instance, serverInfo: Dictionary, remotepath: String, localpath: String) -> CommandReturnStatus:
    """Recursively download a remote folder using SCP, with progress logging.
  serverInfo: Dictionary with keys URL, username, and one of password / ssh key / ssh key filepath.
  remotepath: Absolute path to the remote folder to download.
  localpath: Local path where the folder contents will be placed."""
    async with open_ssh_pipe(instance, serverInfo) as connection:
        if not connection:
            return CommandReturnStatus.Error
        # The destination has to be a PurePath, not a str. asyncssh reads a plain string
        # as scp's own "host:path" syntax, so any local path holding a colon
        # gets split at that colon and the leading half is dialled as a hostname.
        # eg "Star Trek: Next Generation" will trigger it
        await asyncssh.scp(
            (connection, shlex.quote(remotepath.value)),
            PurePath(localpath.value),
            recurse=True,
            progress_handler=partial(file_download_progress_callback,instance,dict()),
        )
    return CommandReturnStatus.Success

@Commands.register_command(category="SSH/SFTP")
async def scp_download_file(instance: Instance, serverInfo: Dictionary, remotepath: String, localpath: String) -> CommandReturnStatus:
    """Download a single file from a remote server using SCP, with progress logging and final speed summary.
  serverInfo: Dictionary with keys URL, username, and one of password / ssh key / ssh key filepath.
  remotepath: Absolute path to the file on the remote server.
  localpath: Local path where the file will be saved."""
    async with open_ssh_pipe(instance, serverInfo) as connection:
        if not connection:
            return CommandReturnStatus.Error
        instance.log_line(f"Downloading '{remotepath.value}'\nto '{localpath.value}'")
        starting_time = datetime.now()
        # Note: PurePath() required for allowing path names with colons
        await asyncssh.scp(
            (connection, shlex.quote(remotepath.value)),
            PurePath(localpath.value),
            recurse=False,
            progress_handler=partial(file_download_progress_callback,instance,dict()),
        )
        ending_time = datetime.now()
        filesize = await asyncio.to_thread(os.path.getsize, localpath.value)
        bytespersecond = filesize // (ending_time - starting_time).total_seconds()
        instance.log_line(f"    {human_readable_filesize(bytespersecond)}/s")
    return CommandReturnStatus.Success


if __name__ == "__main__":
    import asyncio
    
    serverInfo = Dictionary(
        {
            "URL": String("https://rtorrent.merryfox.box.ca/xmlrpc"),
            "username": String(""),
            "password": String(""),
        }
    )
    class FakeInstance:
        def log_line(s:str):
            print(s)
    i = FakeInstance()

    coro = scp_download_folder(i,serverInfo,"remote_path","/tmp")
    asyncio.run(coro)
