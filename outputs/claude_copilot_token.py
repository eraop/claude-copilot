"""Store only the opt-in Copilot token in the current macOS user's private files."""

from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import secrets
import stat

from claude_copilot import PAT


DIRECTORIES = ("Library", "Application Support", "Claude Copilot")
TOKEN_NAME = "copilot-token"
MAX_TOKEN_LENGTH = 4096


@contextmanager
def _token_directory(create=False):
    # Open each directory relative to its parent so a symlink cannot redirect file access.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    uid = os.getuid()
    with ExitStack() as handles:
        directory = os.open(Path.home(), flags)
        handles.callback(os.close, directory)
        home = os.fstat(directory)
        if home.st_uid != uid or home.st_mode & 0o022:
            raise OSError("The home directory ownership or permissions are unsafe.")

        for name in DIRECTORIES:
            if create:
                try:
                    os.mkdir(name, 0o700, dir_fd=directory)
                except FileExistsError:
                    pass
            directory = os.open(name, flags, dir_fd=directory)
            handles.callback(os.close, directory)
            info = os.fstat(directory)
            if info.st_uid != uid or info.st_mode & 0o022:
                raise OSError("The token directory ownership or permissions are unsafe.")
        if stat.S_IMODE(info.st_mode) != 0o700:
            raise OSError("The token directory must have 0700 permissions.")
        yield directory


def _check_token_file(info):
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise OSError("The token must be a regular file owned by the current user with 0600 permissions.")


def _validate_token(token):
    if not isinstance(token, str) or len(token) > MAX_TOKEN_LENGTH or not PAT.fullmatch(token):
        raise ValueError("Enter a valid fine-grained GitHub token.")


def load_token():
    try:
        with _token_directory() as directory:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            descriptor = os.open(TOKEN_NAME, flags, dir_fd=directory)
            with os.fdopen(descriptor, "rb") as file:
                _check_token_file(os.fstat(file.fileno()))
                data = file.read(MAX_TOKEN_LENGTH + 1)
    except FileNotFoundError:
        return ""
    try:
        token = data.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError("The saved token file has an invalid format.") from None
    _validate_token(token)
    return token


def save_token(token):
    _validate_token(token)
    with _token_directory(create=True) as directory:
        try:
            existing = os.stat(TOKEN_NAME, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            _check_token_file(existing)

        temporary = ".copilot-token-" + secrets.token_hex(16)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        descriptor = os.open(temporary, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(descriptor, "wb") as file:
                os.fchmod(file.fileno(), 0o600)
                file.write(token.encode("ascii"))
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, TOKEN_NAME, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass


def delete_token():
    try:
        with _token_directory() as directory:
            _check_token_file(os.stat(TOKEN_NAME, dir_fd=directory, follow_symlinks=False))
            os.unlink(TOKEN_NAME, dir_fd=directory)
    except FileNotFoundError:
        pass
