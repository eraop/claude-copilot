"""Exercise the compact control panel without GitHub or the user's profiles."""

import _tkinter
import contextlib
import faulthandler
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import time
from unittest.mock import patch

import claude_copilot_gui as ui


PAT = "github_pat_compact_gui_fixture"
EXPIRED_PAT = "github_pat_expired_compact_gui_fixture"
AUTH_FAILURE = (
    "GitHub rejected the token (HTTP 401). It may be invalid, expired, or revoked. "
    "Enter a valid token and try again."
)
DEFAULT_MODEL = "claude-sonnet-4.6"
MANUAL_MODEL = "claude-sonnet-4.5"
ENDPOINT = f"127.0.0.1:{ui.gateway.DESKTOP_PORT}"
LOCAL_KEY = ui.gateway.desktop_key(PAT)
SYNC_ERROR = "No eligible active profile was found."


class FixtureWorker:
    def __init__(self, args, **kwargs):
        assert PAT not in args and PAT not in kwargs["env"].values()
        self.session = Path(args[args.index("--gateway-worker") + 1])
        self.stdin = io.StringIO()
        self.stdout = io.StringIO(json.dumps({"type": "ready", "model": "claude-sonnet-4-5", "effort": "high",
                                             "base_url": f"http://{ENDPOINT}"}) + "\n")
        profile_settings = {
            "ANTHROPIC_BASE_URL": f"http://{ENDPOINT}",
            "ANTHROPIC_AUTH_TOKEN": LOCAL_KEY,
        }
        (self.session / "settings.json").write_text(json.dumps({"env": profile_settings}))

    def poll(self):
        return 0 if self.stdin.closed else None

    def kill(self):
        self.stdin.close()


@contextlib.contextmanager
def window():
    root = ui.tk.Tk()
    try:
        panel = ui.ControlPanel(root)
        root.deiconify()
        root.after(250, root.quit)
        root.mainloop()
        yield root, panel
    finally:
        with contextlib.suppress(ui.tk.TclError):
            root.destroy()


def await_event(root, predicate):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        root.tk.dooneevent(_tkinter.DONT_WAIT)
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Timed out while processing GUI events")


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def check_layout(root, panel):
    surface = panel.surface
    screen = (surface.winfo_rootx(), surface.winfo_rooty(), surface.winfo_width(), surface.winfo_height())
    x, y, width, height = screen
    assert (width, height) == (756, 374), screen
    left = 40
    fields_right = 466
    assert tuple(panel.surface.bbox(panel.status_card)) == (488, 76, 716, 352)
    token_box = panel.surface.bbox(panel.token_border)
    assert token_box[0] == left and token_box[2] + 10 == panel.initialize_button.winfo_x(), token_box
    assert panel.model_entry.winfo_x() == panel.effort_entry.winfo_x() == left
    assert panel.model_entry.winfo_width() == panel.effort_entry.winfo_width() == fields_right - left
    assert panel.initialize_button.winfo_x() + panel.initialize_button.winfo_width() == fields_right
    assert panel.token_entry.winfo_y() < panel.model_entry.winfo_y() < panel.effort_entry.winfo_y()
    for widget in (panel.token_entry, panel.eye_button, panel.model_entry, panel.effort_entry, panel.initialize_button,
                   panel.start_button, panel.open_button):
        assert widget.winfo_ismapped(), str(widget)
        assert x <= widget.winfo_rootx() <= x + width - widget.winfo_width(), str(widget)
        assert y <= widget.winfo_rooty() <= y + height - widget.winfo_height(), str(widget)
    assert panel.start_button.winfo_x() == panel.open_button.winfo_x() >= 488
    assert panel.start_button.winfo_width() == panel.open_button.winfo_width()
    assert panel.start_button.winfo_x() + panel.start_button.winfo_width() <= 716
    assert panel.start_button.winfo_y() + panel.start_button.winfo_height() < panel.open_button.winfo_y()
    assert panel.open_button.winfo_y() + panel.open_button.winfo_height() <= 352
    current = panel.surface.itemcget(panel.feedback, "text")
    form_bottom = panel.effort_entry.winfo_y() + panel.effort_entry.winfo_height()
    text_left, top, right, bottom = panel.surface.bbox(panel.feedback)
    assert left - 1 <= text_left < right <= fields_right and form_bottom < top < bottom <= height
    panel.note("This fixture checks that longer feedback still fits in the window. " * 2)
    wrapped_left, wrapped_top, wrapped_right, wrapped_bottom = panel.surface.bbox(panel.feedback)
    assert left - 1 <= wrapped_left < wrapped_right <= fields_right and form_bottom < wrapped_top < wrapped_bottom <= height, (
        wrapped_left, wrapped_top, wrapped_right, wrapped_bottom
    )
    assert wrapped_bottom - wrapped_top > bottom - top
    panel.note(current)
    buttons = {
        widget.cget("text").strip()
        for widget in descendants(root)
        if isinstance(widget, (ui.tk.Button, ui.ttk.Button)) and widget.winfo_ismapped()
        and widget not in (panel.eye_button, panel.initialize_button)
    }
    assert buttons == {"Start", "Reopen Claude Code"}, buttons
    assert isinstance(panel.initialize_button, ui.ttk.Button) and isinstance(panel.eye_button, ui.ttk.Button)
    assert panel.initialize_button.cget("text").strip() == "Initialize"
    labels = {"GitHub Token", "Default Model", "Reasoning Effort"}
    for item in panel.surface.find_all():
        if panel.surface.type(item) != "text":
            continue
        text = panel.surface.itemcget(item, "text")
        if text in labels:
            font = panel.surface.itemcget(item, "font")
            assert root.tk.call("font", "actual", font, "-weight") == "normal", text
            assert int(root.tk.call("font", "actual", font, "-size")) == 10, text
            labels.remove(text)
    assert not labels
    for button in (panel.initialize_button, panel.start_button, panel.open_button):
        text = button.cget("text")
        font = panel.theme.style.lookup(button.cget("style"), "font")
        assert root.tk.call("font", "actual", font, "-weight") == "normal", text
        assert int(root.tk.call("font", "actual", font, "-size")) == 11, text
        text_width = int(root.tk.call("font", "measure", font, text))
        images = root.tk.splitlist(button.cget("image"))
        icon_width = int(root.tk.call("image", "width", images[0])) if images else 0
        assert text_width + icon_width <= button.winfo_width(), (
            text, text_width, icon_width, button.winfo_reqwidth(), button.winfo_width()
        )
        if button.winfo_reqwidth() > button.winfo_width():
            print(f"{text.strip()}: text and icon {text_width + icon_width}, "
                  f"natural {button.winfo_reqwidth()}, drawn {button.winfo_width()} px")
    for button in (panel.start_button, panel.open_button):
        assert 30 <= button.winfo_height() <= 36, button.cget("text")
    assert "lock" not in panel.theme.images
    brand = panel.theme.images["gateway-brand"]
    # Aqua draws the 2x brand artwork through NSImage so it stays sharp on Retina displays.
    assert root.tk.call("image", "type", brand) == "nsimage" and (brand.width(), brand.height()) == (276, 56)
    assert panel.open_button.cget("style") == "CardSecondary.TButton"
    assert panel.theme.style.lookup("CardSecondary.TButton", "foreground") == ui.MUTED
    assert not any(root.resizable()), root.resizable()


def check_settings_button(root, panel):
    surface = panel.surface
    left, top, right, bottom = panel.settings_bounds
    assert right == 716 and top >= 0 and tuple(surface.bbox(panel.settings_icon)) == panel.settings_bounds
    middle_x, middle_y = (left + right) // 2, (top + bottom) // 2

    def hovered():
        return surface.itemcget(panel.settings_backdrop, "state") == "disabled"

    surface.event_generate("<Motion>", x=middle_x, y=middle_y)
    await_event(root, hovered)
    assert surface.itemcget(panel.settings_icon, "image") == str(panel.theme.images["settings-hover"])
    # Aqua's native popup tracks the mouse until dismissed, so capture the call instead.
    with patch.object(ui.tk.Menu, "tk_popup", autospec=True) as popup, \
            patch.object(root, "winfo_pointerxy", return_value=(-1, -1)):
        surface.event_generate("<Button-1>", x=middle_x, y=middle_y)
        await_event(root, lambda: popup.called)
    menu, x, y = popup.call_args.args
    assert menu is panel.settings_menu
    assert x + menu.winfo_reqwidth() == surface.winfo_rootx() + right and y > surface.winfo_rooty() + bottom
    assert not hovered()
    assert surface.itemcget(panel.settings_icon, "image") == str(panel.theme.images["settings"])
    surface.event_generate("<Motion>", x=middle_x, y=middle_y)
    surface.event_generate("<Motion>", x=left - 40, y=middle_y)
    await_event(root, lambda: not hovered())


def check_gateway_card(panel, state, model="—", effort="—", endpoint="—"):
    assert panel.surface.itemcget(panel.state_label, "text") == state
    actual = {key: panel.surface.itemcget(item, "text") for key, item in panel.gateway_values.items()}
    assert actual == {"model": model, "effort": effort, "endpoint": endpoint}, actual


def check_start_color(root, panel, enabled):
    state = ("!disabled",) if enabled else ("disabled",)
    assert panel.start_button.instate(state)
    color = panel.theme.style.lookup(panel.start_button.cget("style"), "foreground", state)
    assert root.winfo_rgb(color) == root.winfo_rgb("#ffffff" if enabled else "#6f6964")
    rgb = tuple(channel // 257 for channel in root.winfo_rgb(color))
    icon = panel.theme.images["play" if enabled else "play-disabled"]
    assert root.tk.splitlist(panel.start_button.cget("image")) == (str(icon),)
    assert any(not icon.transparency_get(x, y) and icon.get(x, y) == rgb
               for x in range(icon.width()) for y in range(icon.height()))


def select_from_combobox(root, combo, value):
    tk = root.tk
    assert tk.call("tk", "windowingsystem") == "aqua"
    y = combo.winfo_height() // 2
    arrow = next(
        x for x in range(combo.winfo_width() - 1, combo.winfo_width() - 48, -1)
        if combo.identify(x, y).endswith("downarrow")
    )
    menu = tk.call("ttk::combobox::PopdownWindow", str(combo)) + ".menu"
    native = menu + "_smoke_original"
    clicked = []
    binding = combo.bind("<<ComboboxSelected>>", lambda _event: clicked.append(combo.get()), add="+")
    tk.call("rename", menu, native)
    # Aqua's native post tracks the mouse until dismissed. Capture the post call
    # while retaining real Tk menu construction, selection, and class bindings.
    try:
        tk.call("set", "::smoke_combo_posted", 0)
        tk.call("proc", menu, "subcommand args", f"""
            if {{$subcommand eq "post"}} {{
                set ::smoke_combo_posted 1
                return
            }}
            tailcall {native} $subcommand {{*}}$args
        """)
        combo.event_generate("<ButtonPress-1>", x=arrow, y=y)
        await_event(root, lambda: int(tk.call("set", "::smoke_combo_posted")) == 1)
        index = combo.cget("values").index(value)
        assert tk.call(menu, "entrycget", index, "-label").strip() == value
        tk.call(menu, "invoke", index)
        await_event(root, lambda: clicked == [value])
        assert combo.get() == value
    finally:
        tk.call("rename", menu, "")
        tk.call("rename", native, menu)
        combo.unbind("<<ComboboxSelected>>", binding)


def assert_restart_prompt(prompt):
    prompt.assert_called_once()
    args, kwargs = prompt.call_args
    assert any("restart" in str(text).lower() for text in (*args, kwargs.get("title", ""), kwargs.get("message", "")))
    assert kwargs.get("default") == "no"


def start_and_check_desktop_sync(root, panel, desktop, open_process, outcome):
    entered = threading.Event()
    release = threading.Event()
    workers = []

    def sync(effort, *, is_running, quit_desktop, reopen, gateway_ready, open_code, restart=False, key=None):
        assert effort == "high" and not open_code and restart and gateway_ready() and key == LOCAL_KEY
        workers.append(panel.process)
        entered.set()
        assert release.wait(4)
        if outcome == "failed":
            raise ui.DesktopProfileRequired(SYNC_ERROR)
        if outcome == "managed":
            raise ui.DesktopSyncError(SYNC_ERROR)
        assert is_running()
        quit_desktop()
        assert gateway_ready()
        reopen()
        return outcome == "changed"

    open_process.reset_mock()
    with patch.object(ui, "claude_desktop_running", return_value=True) as running, \
            patch.object(ui, "quit_claude_desktop") as quit_desktop, \
            patch.object(ui, "sync_desktop_effort", side_effect=sync) as perform_sync, \
            patch.object(ui.messagebox, "askyesno", return_value=outcome != "declined") as prompt:
        panel.eye_button.invoke()
        assert not panel.token_entry.cget("show")
        panel.start_button.invoke()
        assert panel.token_entry.cget("show") and panel.state == "starting"
        perform_sync.assert_not_called()
        prompt.assert_not_called()
        if outcome == "declined":
            await_event(root, lambda: prompt.called and panel.state == "running")
            assert_restart_prompt(prompt)
            perform_sync.assert_not_called()
            quit_desktop.assert_not_called()
            open_process.assert_not_called()
            assert panel.start_button.cget("text").strip() == "Stop"
            assert panel.start_button.instate(("!disabled",)) and panel.open_button.instate(("!disabled",))
            assert panel.surface.itemcget(panel.feedback, "text") == "Gateway running. Claude Desktop restart postponed."
            return panel.process
        try:
            await_event(root, entered.is_set)
            assert_restart_prompt(prompt)
            worker, = workers
            assert panel.syncing_desktop and panel.state == "running"
            assert panel.start_button.instate(("disabled",)) and panel.open_button.instate(("disabled",))
            panel.start_button.invoke()
            panel.open_button.invoke()
            assert panel.process is worker and worker.poll() is None
            open_process.assert_not_called()
        finally:
            release.set()
        await_event(root, lambda: not panel.syncing_desktop)
        perform_sync.assert_called_once()
        feedback = panel.surface.itemcget(panel.feedback, "text")
        if outcome not in ("failed", "managed"):
            running.assert_called_once_with()
            quit_desktop.assert_called_once_with(str(desktop))
            open_process.assert_called_once()
            assert open_process.call_args.args[0] == ["/usr/bin/open", "-g", "-a", str(desktop)]
            assert feedback == "Gateway running. Claude Desktop reopened with High effort.", feedback
        else:
            running.assert_not_called()
            quit_desktop.assert_not_called()
            open_process.assert_not_called()
            assert SYNC_ERROR in feedback, feedback
        if outcome == "failed":
            await_event(root, panel.desktop_link.winfo_ismapped)
        else:
            assert not panel.desktop_link.winfo_ismapped()
        assert panel.start_button.instate(("!disabled",)) and panel.open_button.instate(("!disabled",))
        assert panel.state == "running" and panel.process is worker
        return worker


def check_manual_sync(root, panel, desktop, open_process):
    def sync(effort, *, is_running, quit_desktop, reopen, gateway_ready, open_code, restart=False, key=None):
        assert effort == "high" and open_code and not restart and gateway_ready() and key == LOCAL_KEY
        reopen()
        return False

    open_process.reset_mock()
    with patch.object(ui, "claude_desktop_running", return_value=True), \
            patch.object(ui, "quit_claude_desktop") as quit_desktop, \
            patch.object(ui, "sync_desktop_effort", side_effect=sync) as perform_sync, \
            patch.object(ui.messagebox, "askyesno", return_value=False) as prompt:
        panel.sync_buttons()
        panel.open_button.invoke()
        await_event(root, lambda: perform_sync.called and not panel.syncing_desktop)
        perform_sync.assert_called_once()
        prompt.assert_not_called()
        quit_desktop.assert_not_called()
        open_process.assert_called_once()
        assert open_process.call_args.args[0] == ["/usr/bin/open", "-a", str(desktop), "claude://code/new"]


def stop_fixture_gateway(root, panel, worker):
    assert panel.start_button.cget("text").strip() == "Stop"
    panel.start_button.invoke()
    await_event(root, lambda: panel.process is None)
    assert not worker.session.exists()
    assert panel.state == "idle" and panel.open_button.instate(("disabled",))
    assert panel.start_button.cget("text").strip() == "Start"
    assert not panel.desktop_link.winfo_ismapped()
    check_gateway_card(panel, "Ready", MANUAL_MODEL, "High")


def check_exported_profile(profile):
    raw = profile.read_text()
    saved_profile = json.loads(raw)
    assert saved_profile["inferenceGatewayApiKey"] == LOCAL_KEY
    assert saved_profile["defaultModelEffort"] == "high"
    assert PAT not in raw
    assert stat.S_IMODE(profile.stat().st_mode) == 0o600


def check_setup_link(root, panel, desktop, open_process):
    assert isinstance(panel.desktop_link, ui.ttk.Button)
    assert panel.desktop_link.cget("text") == "Set Up Claude Desktop"
    style = panel.desktop_link.cget("style")
    for state in (("active", "hover"), ("pressed", "active")):
        # Hovering keeps the window background; clam's light button fill must not show through.
        assert panel.theme.style.lookup(style, "background", state) == ui.BG, state
        assert panel.theme.style.lookup(style, "foreground", state) == ui.PRIMARY, state
    installed = []

    def install(profile, *, is_running, quit_desktop, reopen, gateway_ready, switch_from_sign_in):
        assert not switch_from_sign_in
        assert gateway_ready() and is_running()
        assert profile["inferenceGatewayApiKey"] == LOCAL_KEY and profile["defaultModelEffort"] == "high"
        installed.append(profile)
        quit_desktop()
        reopen()
        if len(installed) == 2:
            raise ui.DesktopSetupRequired(SYNC_ERROR)

    open_process.reset_mock()
    with patch.object(ui, "claude_desktop_running", return_value=True), \
            patch.object(ui, "quit_claude_desktop") as quit_desktop, \
            patch.object(ui, "install_desktop_profile", side_effect=install), \
            patch.object(ui, "desktop_sign_in_chosen", return_value=False), \
            patch.object(ui.messagebox, "askyesno", return_value=True) as prompt:
        panel.desktop_link.invoke()
        await_event(root, lambda: installed and not panel.syncing_desktop)
        prompt.assert_called_once()
        quit_desktop.assert_called_once_with(str(desktop))
        assert open_process.call_args.args[0] == ["/usr/bin/open", "-a", str(desktop), "claude://code/new"]
        assert panel.surface.itemcget(panel.feedback, "text").startswith("Claude Desktop now uses the gateway")
        assert not panel.desktop_link.winfo_ismapped()
        panel.settings_menu.invoke(ui.SETUP_DESKTOP_LABEL)
        await_event(root, lambda: len(installed) == 2 and not panel.syncing_desktop)
        assert panel.surface.itemcget(panel.feedback, "text") == SYNC_ERROR
        await_event(root, panel.desktop_link.winfo_ismapped)


def check_export_link(root, panel, save_dialog, destination, menu_dialog_args):
    assert isinstance(panel.desktop_link, ui.ttk.Button)
    assert "Export" in panel.desktop_link.cget("text")
    feedback = panel.surface.itemcget(panel.feedback, "text")
    left, top, right, bottom = panel.surface.bbox(panel.feedback)
    x, y = panel.desktop_link.winfo_x(), panel.desktop_link.winfo_y()
    assert x >= left and x + panel.desktop_link.winfo_width() <= 466
    assert (y >= bottom or (y >= top and x >= right)) and y + panel.desktop_link.winfo_height() <= 374
    save_dialog.reset_mock()
    save_dialog.return_value = ""
    panel.desktop_link.invoke()
    assert save_dialog.call_args_list == [menu_dialog_args]
    assert panel.surface.itemcget(panel.feedback, "text") == feedback
    assert panel.desktop_link.winfo_ismapped() and not destination.exists()

    save_dialog.reset_mock()
    save_dialog.return_value = str(destination)
    panel.desktop_link.invoke()
    assert save_dialog.call_args_list == [menu_dialog_args]
    check_exported_profile(destination)
    await_event(root, lambda: not panel.desktop_link.winfo_ismapped())


def check_worker_buttons(root, panel, home):
    select_from_combobox(root, panel.model_entry, MANUAL_MODEL)
    check_gateway_card(panel, "Ready", MANUAL_MODEL, "Auto")
    assert panel.effort_entry.cget("values") == ("Auto", "Low", "High")
    select_from_combobox(root, panel.effort_entry, "High")
    check_gateway_card(panel, "Ready", MANUAL_MODEL, "High")
    desktop = home / "fixture Claude.app"
    profile = home / "fixture Claude profile.json"
    with patch.object(ui.subprocess, "Popen", side_effect=FixtureWorker), \
            patch.object(ui.subprocess, "run") as open_process, \
            patch.object(ui, "find_claude_desktop", return_value=desktop), \
            patch.object(ui.filedialog, "asksaveasfilename", return_value=str(profile)) as save_dialog:
        check_idle_desktop(root, panel, desktop, open_process, profile)
        action = panel.start_button
        bounds = (action.winfo_x(), action.winfo_y(), action.winfo_width(), action.winfo_height())
        worker = start_and_check_desktop_sync(root, panel, desktop, open_process, "changed")
        assert json.loads(worker.stdin.getvalue()) == {
            "token": PAT, "model": MANUAL_MODEL, "effort": "high", "desktop": True,
            "models": {
                MANUAL_MODEL: {"name": "Fixture Sonnet 4.5", "effort_levels": ["low", "high"],
                               "adaptive_thinking": "optional"},
                DEFAULT_MODEL: {"name": "Fixture Sonnet 4.6", "effort_levels": ["low", "high"],
                                "adaptive_thinking": "optional"},
            },
        }
        assert panel.start_button is action and action.cget("text").strip() == "Stop"
        assert (action.winfo_x(), action.winfo_y(), action.winfo_width(), action.winfo_height()) == bounds
        assert action.instate(("!disabled",))
        assert panel.open_button.instate(("!disabled",))
        assert panel.model.get() == MANUAL_MODEL
        check_gateway_card(panel, "Running", MANUAL_MODEL, "High", ENDPOINT)
        panel.settings_menu.invoke(ui.EXPORT_DESKTOP_LABEL)
        menu_dialog_args = save_dialog.call_args
        check_exported_profile(profile)
        assert "defaultModelEffort" not in ui.desktop_profile(LOCAL_KEY)
        panel.open_button.invoke()
        assert open_process.call_args.args[0] == ["/usr/bin/open", "-a", str(desktop), "claude://code/new"]
        check_manual_sync(root, panel, desktop, open_process)
        stop_fixture_gateway(root, panel, worker)
        for outcome in ("unchanged", "declined", "managed", "failed"):
            worker = start_and_check_desktop_sync(root, panel, desktop, open_process, outcome)
            if outcome == "failed":
                check_setup_link(root, panel, desktop, open_process)
                check_export_link(root, panel, save_dialog, home / "fixture link export.json", menu_dialog_args)
                with patch.object(ui, "claude_desktop_running", return_value=True), \
                        patch.object(ui, "quit_claude_desktop"), \
                        patch.object(ui, "sync_desktop_effort", side_effect=ui.DesktopProfileRequired(SYNC_ERROR)):
                    panel.sync_buttons()
                    panel.open_button.invoke()
                    await_event(root, panel.desktop_link.winfo_ismapped)
            stop_fixture_gateway(root, panel, worker)


def menu_labels(panel):
    menu = panel.settings_menu
    return [menu.entrycget(index, "label") if menu.type(index) != "separator" else "-"
            for index in range(menu.index("end") + 1)]


def menu_enabled(panel, label):
    return panel.settings_menu.entrycget(label, "state") == "normal"


def check_settings_menu(panel, initialized):
    labels = menu_labels(panel)
    expected = [ui.RESET_LABEL, "-", ui.HELP_LABEL]
    if initialized:
        expected = [ui.SETUP_DESKTOP_LABEL, ui.EXPORT_DESKTOP_LABEL, "-", *expected]
        for label in (ui.SETUP_DESKTOP_LABEL, ui.EXPORT_DESKTOP_LABEL):
            assert menu_enabled(panel, label), label
    assert labels == expected, labels
    assert not any(label.endswith(("…", "...")) for label in labels), labels


def check_idle_desktop(root, panel, desktop, open_process, profile):
    """Set Up and Export only need an initialized token, not a running gateway."""
    assert panel.state == "idle" and panel.process is None
    check_settings_menu(panel, initialized=True)
    profile.unlink(missing_ok=True)
    panel.settings_menu.invoke(ui.EXPORT_DESKTOP_LABEL)
    check_exported_profile(profile)
    installed = []

    def install(settings, *, is_running, quit_desktop, reopen, gateway_ready, switch_from_sign_in):
        assert not switch_from_sign_in
        assert gateway_ready is None and is_running()
        assert settings == ui.desktop_profile(LOCAL_KEY, "high")
        installed.append(settings)
        quit_desktop()
        reopen()

    open_process.reset_mock()
    with patch.object(ui, "claude_desktop_running", return_value=True), \
            patch.object(ui, "quit_claude_desktop") as quit_desktop, \
            patch.object(ui, "install_desktop_profile", side_effect=install), \
            patch.object(ui, "desktop_sign_in_chosen", return_value=False), \
            patch.object(ui.messagebox, "askyesno", return_value=True) as prompt:
        panel.settings_menu.invoke(ui.SETUP_DESKTOP_LABEL)
        await_event(root, lambda: installed and not panel.syncing_desktop)
    prompt.assert_called_once()
    assert "Click Start" in prompt.call_args.kwargs["detail"]
    quit_desktop.assert_called_once_with(str(desktop))
    assert open_process.call_args.args[0] == ["/usr/bin/open", "-g", "-a", str(desktop)]
    feedback = panel.surface.itemcget(panel.feedback, "text")
    assert feedback == "Claude Desktop now uses the gateway. Click Start to use it in Claude Code.", feedback
    assert panel.state == "idle" and panel.process is None


def check_reset(root, panel, store, models):
    panel.initialize_button.invoke()
    await_event(root, lambda: panel.start_button.instate(("!disabled",)))
    with patch.object(ui.subprocess, "Popen", side_effect=FixtureWorker), \
            patch.object(ui, "find_claude_desktop", return_value=None):
        panel.start_button.invoke()
        await_event(root, lambda: panel.state == "running")
        worker = panel.process
        assert menu_enabled(panel, ui.RESET_LABEL)
        with patch.object(ui.messagebox, "askokcancel", return_value=False) as prompt:
            panel.settings_menu.invoke(ui.RESET_LABEL)
        assert "gateway will stop" in prompt.call_args.kwargs["detail"]
        assert panel.state == "running" and store.exists() and panel.catalog
        with patch.object(ui.messagebox, "askokcancel", return_value=True):
            panel.settings_menu.invoke(ui.RESET_LABEL)
        await_event(root, lambda: panel.process is None)
    assert not worker.session.exists() and not store.exists()
    assert panel.state == "idle" and panel.token.get() == "" and not panel.catalog
    assert panel.model.get() == "Auto" and panel.effort.get() == "Auto"
    assert panel.surface.itemcget(panel.feedback, "text") == "Reset. Enter a GitHub token and click Initialize."
    check_uninitialized(root, panel)
    assert menu_enabled(panel, ui.RESET_LABEL)
    panel.token.set(PAT)
    with patch.object(ui.messagebox, "askokcancel", return_value=True) as prompt:
        panel.settings_menu.invoke(ui.RESET_LABEL)
    assert "gateway" not in prompt.call_args.kwargs["detail"]
    assert panel.token.get() == "" and not store.exists()


def check_uninitialized(root, panel):
    check_settings_menu(panel, initialized=False)
    check_start_color(root, panel, enabled=False)
    assert not panel.desktop_link.winfo_ismapped()
    assert panel.model_entry.instate(("disabled",)) and panel.effort_entry.instate(("disabled",))
    assert panel.open_button.instate(("disabled",))
    check_gateway_card(panel, "Not initialized")
    with patch.object(ui.subprocess, "Popen") as spawn, patch.object(ui.messagebox, "askyesno") as prompt:
        panel.start_button.invoke()
        panel.start()
        spawn.assert_not_called()
        prompt.assert_not_called()


def reject_initialization(root, panel, models):
    previous_calls = models.call_count
    models.side_effect = ui.gateway.GatewayError(AUTH_FAILURE)
    try:
        panel.initialize_button.invoke()
        assert panel.initialize_button.instate(("disabled",))
        await_event(root, lambda: panel.surface.itemcget(panel.feedback, "text") == AUTH_FAILURE)
    finally:
        models.side_effect = None
    assert models.call_count == previous_calls + 1
    check_uninitialized(root, panel)
    assert not panel.catalog
    assert panel.token_entry.cget("state") == "normal"
    assert panel.token_entry.cget("show")


def main():
    faulthandler.dump_traceback_later(14, exit=True)
    try:
        with tempfile.TemporaryDirectory(prefix="claude-copilot-compact-smoke-") as folder:
            home = Path(folder)
            store = home.joinpath(*ui.token_store.DIRECTORIES, ui.token_store.TOKEN_NAME)
            catalog = {
                MANUAL_MODEL: ui.gateway.CopilotModel("Fixture Sonnet 4.5", ("low", "high"), "optional"),
                DEFAULT_MODEL: ui.gateway.CopilotModel("Fixture Sonnet 4.6", ("low", "high"), "optional"),
            }

            with patch.dict(os.environ, {"HOME": str(home)}), \
                    patch.object(Path, "home", return_value=home), \
                    patch.object(ui.token_store, "save_token", wraps=ui.token_store.save_token) as save, \
                    patch.object(ui.gateway, "load_model_catalog", return_value=catalog) as models, \
                    patch.object(ui.gateway, "check_inference", side_effect=AssertionError("Test billed an inference")):
                with window() as (root, panel):
                    check_layout(root, panel)
                    check_settings_button(root, panel)
                    assert panel.token.get() == "" and bool(panel.token_entry.cget("show"))
                    assert panel.token_hint.winfo_ismapped()
                    assert panel.model.get() == "Auto" and panel.effort.get() == "Auto"
                    check_uninitialized(root, panel)
                    panel.token.set("invalid")
                    panel.initialize_button.invoke()
                    assert not models.called and not save.called
                    panel.token.set(EXPIRED_PAT)
                    reject_initialization(root, panel, models)
                    assert panel.token.get() == EXPIRED_PAT and not save.called and not store.exists()
                    panel.token.set(PAT)
                    check_uninitialized(root, panel)
                    assert not store.exists()
                    assert not panel.token_hint.winfo_ismapped()
                    panel.eye_button.invoke()
                    assert not panel.token_entry.cget("show") and panel.eye_button.cget("text") == "Hide Token"
                    panel.eye_button.invoke()
                    assert panel.token_entry.cget("show") and panel.eye_button.cget("text") == "Show Token"
                    panel.eye_button.invoke()
                    assert not panel.token_entry.cget("show")
                    panel.initialize_button.invoke()
                    assert panel.token_entry.cget("show")
                    await_event(root, lambda: store.exists() and panel.start_button.instate(("!disabled",)))
                    assert models.call_count == 2 and models.call_args.args[0] == PAT
                    save.assert_called_once_with(PAT)
                    assert stat.S_IMODE(store.stat().st_mode) == 0o600
                    assert ui.token_store.load_token() == PAT
                    assert set(panel.model_entry.cget("values")) == set(catalog)
                    assert panel.model.get() == DEFAULT_MODEL
                    assert panel.model_entry.instate(("readonly", "!disabled"))
                    assert panel.effort_entry.instate(("readonly", "!disabled"))
                    assert bool(panel.token_entry.cget("show"))
                    check_start_color(root, panel, enabled=True)
                    check_settings_menu(panel, initialized=True)
                    check_gateway_card(panel, "Ready", DEFAULT_MODEL, "Auto")
                    select_from_combobox(root, panel.model_entry, MANUAL_MODEL)
                    panel.initialize_button.invoke()
                    await_event(root, lambda: panel.start_button.instate(("!disabled",)))
                    assert models.call_count == 3 and panel.model.get() == MANUAL_MODEL
                    check_gateway_card(panel, "Ready", MANUAL_MODEL, "Auto")
                    panel.token.set(EXPIRED_PAT)
                    check_uninitialized(root, panel)
                    assert not panel.catalog and panel.model_entry.cget("values") == ("Auto",)
                    panel.token.set(PAT)
                    check_uninitialized(root, panel)
                    panel.initialize_button.invoke()
                    await_event(root, lambda: panel.start_button.instate(("!disabled",)))
                    assert models.call_count == 4 and panel.model.get() == DEFAULT_MODEL
                    reject_initialization(root, panel, models)
                    assert panel.token.get() == PAT and ui.token_store.load_token() == PAT
                    save.assert_called_once_with(PAT)
                    panel.initialize_button.invoke()
                    await_event(root, lambda: panel.start_button.instate(("!disabled",)))
                    assert models.call_count == 6 and panel.model.get() == DEFAULT_MODEL
                    check_worker_buttons(root, panel, home)
                    assert models.call_count == 6

                with window() as (root, panel):
                    # A saved token initializes on launch without clicking Initialize.
                    await_event(root, lambda: panel.token.get() == PAT and panel.start_button.instate(("!disabled",)))
                    check_layout(root, panel)
                    assert bool(panel.token_entry.cget("show"))
                    assert models.call_count == 7 and models.call_args.args[0] == PAT
                    check_gateway_card(panel, "Ready", DEFAULT_MODEL, "Auto")
                    check_reset(root, panel, store, models)
        print("Layout, initialization and token gating, Start colors, cached worker startup, restart prompts, Settings and Reset passed.")
    finally:
        faulthandler.cancel_dump_traceback_later()


if __name__ == "__main__":
    main()
