"""Update reasoning effort in the active, local Claude Desktop gateway profile."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import pwd
import stat
from subprocess import SubprocessError
from threading import Lock
from uuid import UUID, uuid4

from claude_copilot import DESKTOP_PORT, EFFORT_LEVELS, HOST


MANAGED_PREFERENCES = Path("/Library/Managed Preferences")
MANAGED_PROFILE = "com.anthropic.claudefordesktop.plist"
MAX_CONFIG_BYTES = 4 * 1024 * 1024
_WRITE_LOCK = Lock()


class DesktopSyncError(Exception):
    pass


class DesktopProfileRequired(DesktopSyncError):
    pass


@dataclass(frozen=True)
class _File:
    identity: tuple
    raw: bytes
    data: dict


@dataclass(frozen=True)
class _ActiveProfile:
    directory: tuple
    name: str
    metadata: _File
    profile: _File


def _identity(info):
    return info.st_dev, info.st_ino, info.st_uid, info.st_mode, info.st_mtime_ns


def _open_directory(stack, path, parent=None):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    stack.callback(os.close, descriptor)
    info = os.fstat(descriptor)
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise DesktopSyncError("The Claude Desktop configuration directory is not private to this macOS user.")
    return descriptor


def _read_json(directory, name):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    descriptor = os.open(name, flags, dir_fd=directory)
    with os.fdopen(descriptor, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise DesktopSyncError("A Claude Desktop configuration file is not private to this macOS user.")
        raw = file.read(MAX_CONFIG_BYTES + 1)
        if len(raw) > MAX_CONFIG_BYTES or _identity(info) != _identity(os.fstat(file.fileno())):
            raise DesktopSyncError("A Claude Desktop configuration file is too large or changed during sync.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise DesktopSyncError("A Claude Desktop configuration file contains invalid JSON.") from error
    if not isinstance(data, dict):
        raise DesktopSyncError("A Claude Desktop configuration file must contain a JSON object.")
    return _File(_identity(info), raw, data)


def _active_name(metadata):
    active = metadata.get("appliedId")
    entries = metadata.get("entries")
    try:
        valid_id = isinstance(active, str) and str(UUID(active)) == active
    except ValueError:
        valid_id = False
    if not valid_id or not isinstance(entries, list) or not any(
        isinstance(entry, dict) and entry.get("id") == active for entry in entries
    ):
        raise DesktopProfileRequired(
            "Claude Desktop has no valid active local profile. Apply your gateway configuration first."
        )
    return f"{active}.json"


@contextmanager
def _active_profile(home):
    username = pwd.getpwuid(os.getuid()).pw_name
    with ExitStack() as stack:
        try:
            for path in (MANAGED_PREFERENCES / MANAGED_PROFILE, MANAGED_PREFERENCES / username / MANAGED_PROFILE):
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                raise DesktopSyncError("Claude Desktop is managed by your organization. Sync needs a local profile.")
            directory = _open_directory(stack, home)
            for component in ("Library", "Application Support", "Claude-3p"):
                directory = _open_directory(stack, component, directory)
            mode = _read_json(directory, "claude_desktop_config.json")
            if mode.data.get("deploymentMode") != "3p":
                raise DesktopProfileRequired("Claude Desktop is not using its third-party configuration.")

            library = _open_directory(stack, "configLibrary", directory)
            metadata = _read_json(library, "_meta.json")
            if metadata.data.get("hybridPointer"):
                raise DesktopSyncError("The active Claude Desktop configuration is supplied by a remote server.")
            name = _active_name(metadata.data)
            profile = _read_json(library, name)
        except FileNotFoundError as error:
            raise DesktopProfileRequired(
                "Claude Desktop has no active local gateway profile. Import and apply it once."
            ) from error
        except OSError as error:
            raise DesktopSyncError("Could not read the active Claude Desktop configuration safely.") from error

        data = profile.data
        if any(data.get(key) for key in (
            "bootstrapUrl", "bootstrapEnabled", "bootstrap", "hybridPointer",
        )):
            raise DesktopSyncError("The active Claude Desktop configuration is supplied by a remote server.")
        key = data.get("inferenceGatewayApiKey")
        if (
            data.get("inferenceProvider") != "gateway"
            or data.get("inferenceGatewayBaseUrl") != f"http://{HOST}:{DESKTOP_PORT}"
            or data.get("inferenceCredentialKind") != "static"
            or data.get("inferenceGatewayAuthScheme", "bearer") != "bearer"
            or not isinstance(key, str) or not key
            or data.get("inference")
        ):
            raise DesktopProfileRequired("The active Claude Desktop profile is not the local Claude Copilot gateway.")
        info = os.fstat(library)
        yield _ActiveProfile((info.st_dev, info.st_ino), name, metadata, profile), library


def _assert_current(home, expected):
    try:
        with _active_profile(home) as (current, _):
            if current != expected:
                raise DesktopSyncError("The active Claude Desktop configuration changed during sync. Try again.")
    except DesktopProfileRequired as error:
        raise DesktopSyncError(str(error)) from error


def _replace_profile(directory, name, raw, data, verify):
    temporary = f".claude-copilot-sync-{uuid4().hex}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(temporary, flags, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
            saved = _File(_identity(os.fstat(file.fileno())), raw, data)
        with _WRITE_LOCK:
            verify()
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        temporary = None
        return saved
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass


def sync_desktop_effort(
    effort, *, is_running, quit_desktop, reopen, gateway_ready, home=None, open_code=True, restart=False,
):
    """Apply the effort and optionally open Code or force a fresh Claude launch."""
    if effort not in ("", *EFFORT_LEVELS):
        raise DesktopSyncError("Choose a valid reasoning effort level.")
    home = Path.home() if home is None else Path(home)

    def require_gateway():
        if not gateway_ready():
            raise DesktopSyncError("Start the Claude Copilot gateway before syncing reasoning effort.")

    try:
        require_gateway()
        with _active_profile(home) as (original, library):
            updated = dict(original.profile.data)
            if effort:
                updated["defaultModelEffort"] = effort
            else:
                updated.pop("defaultModelEffort", None)
            updated["alwaysStartWithDefaultModel"] = True
            changed = (
                updated != original.profile.data
                or original.profile.data.get("alwaysStartWithDefaultModel") is not True
            )

            if not changed and not restart:
                require_gateway()
                _assert_current(home, original)
                if open_code:
                    reopen()
                return False

            was_running = is_running()
            written = None
            try:
                if was_running:
                    quit_desktop()

                def verify_stopped():
                    require_gateway()
                    if is_running():
                        raise DesktopSyncError("Claude Desktop is still running. Quit it before syncing reasoning effort.")
                    _assert_current(home, original)

                if changed:
                    raw = (json.dumps(updated, ensure_ascii=True, indent=2) + "\n").encode()
                    written = _replace_profile(library, original.name, raw, updated, verify_stopped)
                else:
                    verify_stopped()
                require_gateway()
                if open_code or restart or was_running:
                    reopen()
            except (DesktopSyncError, OSError, SubprocessError) as error:
                try:
                    if is_running():
                        raise DesktopSyncError("Claude Desktop is running, so its profile could not be safely restored.")
                    if written is not None:
                        def verify_restore():
                            if is_running():
                                raise DesktopSyncError("Claude Desktop is running. Its profile could not be restored.")
                            _assert_current(home, replace(original, profile=written))

                        _replace_profile(
                            library, original.name, original.profile.raw, original.profile.data, verify_restore,
                        )
                    else:
                        _assert_current(home, original)
                except (DesktopSyncError, OSError, SubprocessError):
                    if written is not None:
                        raise DesktopSyncError("Could not finish syncing. Check the active profile in Claude Desktop.") from error
                else:
                    try:
                        if was_running and gateway_ready() and not is_running():
                            reopen()
                    except (DesktopSyncError, OSError, SubprocessError):
                        pass
                    if written is not None and isinstance(error, (OSError, SubprocessError)):
                        raise DesktopSyncError("Could not open Claude Desktop. Its previous configuration was restored.") from error
                raise
            return changed
    except (OSError, SubprocessError) as error:
        raise DesktopSyncError("Could not sync reasoning effort and open Claude Desktop.") from error
