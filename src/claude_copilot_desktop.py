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
# Claude Desktop keeps its third-party files under this folder in every mode. At launch it applies the local
# library's active profile, and a profile that sets inferenceProvider starts it in third-party mode unless
# MODE_FILE records that the person chose Claude.ai sign-in ("1p").
THIRD_PARTY_FOLDER = "Claude-3p"
MODE_FILE = "claude_desktop_config.json"
MODE_KEY = "deploymentMode"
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


def _read_mode(directory):
    try:
        return _read_json(directory, MODE_FILE)
    except FileNotFoundError:
        return None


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
            "Claude Desktop has no valid active local profile. Set up Claude Desktop with the gateway first."
        )
    return f"{active}.json"


def _reject_managed():
    username = pwd.getpwuid(os.getuid()).pw_name
    for path in (MANAGED_PREFERENCES / MANAGED_PROFILE, MANAGED_PREFERENCES / username / MANAGED_PROFILE):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise DesktopSyncError("Claude Desktop is managed by your organization. Sync needs a local profile.")


@contextmanager
def _active_profile(home):
    with ExitStack() as stack:
        try:
            _reject_managed()
            directory = _open_directory(stack, home)
            for component in ("Library", "Application Support", THIRD_PARTY_FOLDER):
                directory = _open_directory(stack, component, directory)
            mode = _read_mode(directory)
            if mode is not None and mode.data.get(MODE_KEY) == "1p":
                raise DesktopProfileRequired("Claude Desktop is set to sign in with Claude.ai.")

            library = _open_directory(stack, "configLibrary", directory)
            metadata = _read_json(library, "_meta.json")
            if metadata.data.get("hybridPointer"):
                raise DesktopSyncError("The active Claude Desktop configuration is supplied by a remote server.")
            name = _active_name(metadata.data)
            profile = _read_json(library, name)
        except FileNotFoundError as error:
            raise DesktopProfileRequired(
                "Claude Desktop has no active local gateway profile. Set it up once."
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
    effort, *, is_running, quit_desktop, reopen, gateway_ready, home=None, open_code=True, restart=False, key=None,
):
    """Apply the effort, and the gateway key when given, then optionally open Code or force a fresh launch.

    The key follows the GitHub token, so passing it keeps the profile working after the token changes.
    """
    if effort not in ("", *EFFORT_LEVELS):
        raise DesktopSyncError("Choose a valid reasoning effort level.")
    if key is not None and (not isinstance(key, str) or not key):
        raise DesktopSyncError("The gateway key is invalid.")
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
            if key is not None:
                updated["inferenceGatewayApiKey"] = key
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


PROFILE_NAME = "Claude Copilot Gateway"
_REMOTE_KEYS = ("bootstrapUrl", "bootstrapEnabled", "bootstrap", "hybridPointer", "inference")


class DesktopSetupRequired(DesktopSyncError):
    pass


class DesktopSignInChosen(DesktopSetupRequired):
    """Claude Desktop records that the person chose Claude.ai sign-in, so setup needs their consent to switch."""


def _open_third_party_folder(stack, home, *, create):
    directory = _open_directory(stack, home)
    for component in ("Library", "Application Support"):
        directory = _open_directory(stack, component, directory)
    if create:
        try:
            os.mkdir(THIRD_PARTY_FOLDER, 0o700, dir_fd=directory)
        except FileExistsError:
            pass
    return _open_directory(stack, THIRD_PARTY_FOLDER, directory)


def desktop_sign_in_chosen(home=None):
    """Return whether Claude Desktop records a choice of Claude.ai sign-in over third-party inference."""
    home = Path.home() if home is None else Path(home)
    try:
        with ExitStack() as stack:
            mode = _read_mode(_open_third_party_folder(stack, home, create=False))
    except (OSError, DesktopSyncError):
        return False
    return mode is not None and mode.data.get(MODE_KEY) == "1p"


def _gateway_entry(library, metadata):
    """Return the id and file of the library's Claude Copilot profile, preferring the applied one."""
    entries = metadata.get("entries", [])
    if not isinstance(entries, list):
        raise DesktopSyncError("The Claude Desktop configuration library is malformed.")
    found = []
    for entry in entries:
        identifier = entry.get("id") if isinstance(entry, dict) else None
        try:
            if not isinstance(identifier, str) or str(UUID(identifier)) != identifier:
                continue
            profile = _read_json(library, f"{identifier}.json")
        except (ValueError, FileNotFoundError):
            continue
        if (profile.data.get("inferenceProvider") == "gateway"
                and profile.data.get("inferenceGatewayBaseUrl") == f"http://{HOST}:{DESKTOP_PORT}"):
            found.append((identifier, profile))
    for identifier, profile in found:
        if identifier == metadata.get("appliedId"):
            return identifier, profile
    return found[0] if found else (None, None)


def install_desktop_profile(
    profile, *, is_running, quit_desktop, reopen, gateway_ready=None, home=None, switch_from_sign_in=False,
):
    """Add or update the gateway profile in Claude Desktop's local library and apply it.

    Claude Desktop starts in third-party mode once its library applies a gateway profile, so the library is
    created when Claude Desktop has never used third-party inference. If the person chose Claude.ai sign-in,
    setup switches the recorded choice only with switch_from_sign_in.

    With a running gateway (gateway_ready given), Claude is opened afterwards. Without one, the profile is
    only written, and Claude is reopened only if setup had to quit it.
    """
    home = Path.home() if home is None else Path(home)
    launch = gateway_ready is not None

    def require_gateway():
        if launch and not gateway_ready():
            raise DesktopSyncError("The Claude Copilot gateway stopped. Start it and try again.")

    try:
        require_gateway()
        with ExitStack() as stack:
            _reject_managed()
            directory = _open_third_party_folder(stack, home, create=True)
            mode = _read_mode(directory)
            switch_mode = mode is not None and mode.data.get(MODE_KEY) == "1p"
            if switch_mode and not switch_from_sign_in:
                raise DesktopSignInChosen(
                    "Claude Desktop is set to sign in with Claude.ai. Set it up again and allow switching "
                    "to third-party inference, or export the configuration and import it there."
                )
            try:
                os.mkdir("configLibrary", 0o700, dir_fd=directory)
            except FileExistsError:
                pass
            library = _open_directory(stack, "configLibrary", directory)
            try:
                metadata = _read_json(library, "_meta.json")
            except FileNotFoundError:
                metadata = None
            meta = dict(metadata.data) if metadata else {}
            if meta.get("hybridPointer"):
                raise DesktopSyncError("The active Claude Desktop configuration is supplied by a remote server.")

            identifier, existing = _gateway_entry(library, meta)
            if existing is None:
                identifier = str(uuid4())
                meta["entries"] = [*meta.get("entries", []), {"id": identifier, "name": PROFILE_NAME}]
                updated = dict(profile)
            else:
                updated = {key: value for key, value in existing.data.items() if key not in _REMOTE_KEYS}
                updated.pop("defaultModelEffort", None)
                updated.update(profile)
            meta["appliedId"] = identifier
            name = f"{identifier}.json"
            unchanged = (not switch_mode and existing is not None and metadata is not None
                         and (updated, meta) == (existing.data, metadata.data))

            was_running = is_running()
            if unchanged:
                if launch and not was_running:
                    reopen()
                return False

            def verify():
                require_gateway()
                if is_running():
                    raise DesktopSyncError("Claude Desktop is still running. Quit it before setting it up.")
                for folder, expected, file_name in (
                    (library, metadata, "_meta.json"), (library, existing, name), (directory, mode, MODE_FILE),
                ):
                    try:
                        current = _read_json(folder, file_name)
                    except FileNotFoundError:
                        current = None
                    if (current and current.identity) != (expected and expected.identity):
                        raise DesktopSyncError("The Claude Desktop configuration changed during setup. Try again.")

            if was_running:
                quit_desktop()
            profile_raw = (json.dumps(updated, ensure_ascii=True, indent=2) + "\n").encode()
            _replace_profile(library, name, profile_raw, updated, verify)
            try:
                meta_raw = (json.dumps(meta, ensure_ascii=True, indent=2) + "\n").encode()
                _replace_profile(library, "_meta.json", meta_raw, meta, lambda: None)
            except OSError:
                if existing is None:
                    os.unlink(name, dir_fd=library)
                else:
                    _replace_profile(library, name, existing.raw, existing.data, lambda: None)
                if was_running:
                    reopen()
                raise
            if switch_mode:
                # Record third-party inference the way Claude Desktop does when the person picks it.
                chosen = dict(mode.data, **{MODE_KEY: "3p"})
                try:
                    mode_raw = (json.dumps(chosen, ensure_ascii=True, indent=2) + "\n").encode()
                    _replace_profile(directory, MODE_FILE, mode_raw, chosen, lambda: None)
                except OSError:
                    if was_running:
                        reopen()
                    raise
            if launch or was_running:
                reopen()
            return True
    except (OSError, SubprocessError) as error:
        raise DesktopSyncError("Could not set up Claude Desktop with the gateway configuration.") from error
