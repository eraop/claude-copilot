#!/usr/bin/env python3
"""Local control panel for the Claude Copilot gateway."""

from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import plistlib
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
import uuid

import claude_copilot as gateway
from claude_copilot_desktop import (DesktopProfileRequired, DesktopSetupRequired, DesktopSyncError,
                                    desktop_sign_in_chosen, install_desktop_profile, sync_desktop_effort)
import claude_copilot_token as token_store

try:
    from _claude_copilot_native import apply_window_appearance, claude_desktop_running, quit_claude_desktop
except ImportError:
    apply_window_appearance = None
    claude_desktop_running = None
    quit_claude_desktop = None


CORE = Path(gateway.__file__).resolve()
AUTO_MODEL = "Auto"
AUTO_EFFORT = "Auto"
EFFORT_LABELS = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "Extra High", "max": "Max"}
EFFORT_VALUES = {label: value for value, label in EFFORT_LABELS.items()}
WINDOW_WIDTH = 756
WINDOW_HEIGHT = 374
CONTENT_LEFT = 40
CONTENT_RIGHT = 716
CARD_LEFT = 488
CARD_TOP = 76
CARD_BOTTOM = 352
FORM_WIDTH = CARD_LEFT - 22 - CONTENT_LEFT
ASSETS = Path(__file__).with_name("assets")
PALETTE = dict(re.findall(r"--cc-([a-z-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;",
                          (ASSETS / "palette.css").read_text(encoding="utf-8")))
BG = PALETTE["background"]
PANEL = PALETTE["surface"]
FIELD = PALETTE["input"]
INK = PALETTE["text"]
MUTED = PALETTE["text-muted"]
LINE = PALETTE["border"]
ACCENT = PALETTE["accent-outline"]
PRIMARY = PALETTE["accent"]
PRIMARY_INK = PALETTE["accent-text"]
DIM = PALETTE["text-dim"]
SUCCESS = PALETTE["success"]
ERROR = PALETTE["error"]
CARD_LINE = PALETTE["card-border"]
OFF_INK = PALETTE["disabled-text"]
DANGER = (PALETTE["danger-surface"], PALETTE["danger-border"])
DANGER_INK = PALETTE["danger-text"]
FONT = "Avenir Next"
TEXT_SIZE = 11
BUTTON_HEIGHT = 34
# Buttons, inputs, pickers and the gateway card all share one corner radius and one border color.
RADIUS = 8
TOKEN_TOP = 98
INITIALIZE_WIDTH = 112
INITIALIZE_BOUNDS = (CONTENT_LEFT + FORM_WIDTH - INITIALIZE_WIDTH, TOKEN_TOP, INITIALIZE_WIDTH, BUTTON_HEIGHT)
PICKER_BOUNDS = {"Model": (CONTENT_LEFT, 166, FORM_WIDTH, BUTTON_HEIGHT),
                 "Effort": (CONTENT_LEFT, 234, FORM_WIDTH, BUTTON_HEIGHT)}
SETTINGS_SIZE = 28
SETUP_DESKTOP_LABEL = "Set Up Claude Desktop"
EXPORT_DESKTOP_LABEL = "Export Claude Desktop Configuration"
RESET_LABEL = "Reset Claude Copilot"
HELP_LABEL = "Claude Copilot Help"
HELP_TITLE = "How to Use Claude Copilot"
HELP_TEXT = (
    "1. Create a GitHub fine-grained token with the Copilot Requests permission "
    "(github.com/settings/personal-access-tokens/new → Add permissions → Copilot Requests).\n\n"
    "2. Paste the token and click Initialize to validate it and load the models.\n\n"
    "3. Choose a model and reasoning effort, then click Start to run the local gateway.\n\n"
    "4. Open Settings → Set Up Claude Desktop once. Claude Desktop restarts in third-party "
    "inference mode and opens Claude Code.\n\n"
    "5. Keep the gateway running while you use Claude Code. Click Reopen Claude Code to bring it back.\n\n"
    "If setup fails, use Settings → Export Claude Desktop Configuration and import the file in Claude Desktop "
    "under Developer → Configure Third-Party Inference, then delete the exported file."
)
def app_version():
    """Return the bundle's version, or the one the build script will stamp when running from source."""
    here = Path(__file__).resolve().parent
    try:
        return plistlib.loads((here.parent / "Info.plist").read_bytes())["CFBundleShortVersionString"]
    except (OSError, KeyError, plistlib.InvalidFileException):
        pass
    try:
        match = re.search(r'^APP_VERSION = "([^"]+)"', (here.parent / "macos" / "build_app.py").read_text(),
                          re.M)
    except OSError:
        match = None
    return match.group(1) if match else ""


DESKTOP_LINKS = {"setup": "Set Up Claude Desktop", "export": "Export Configuration"}


def rgb(color):
    return bytes.fromhex(color[1:])


def blend(bottom, top, amount):
    return bytes(round(start + (end - start) * amount) for start, end in zip(bottom, top))


def blend_color(bottom, top, amount):
    return "#" + blend(rgb(bottom), rgb(top), amount).hex()


SELECTION = blend_color(FIELD, PRIMARY, 0.30)
DISABLED_LINE = blend_color(LINE, PANEL, 0.24)
OFF = (PALETTE["disabled-surface"], DISABLED_LINE)


def find_claude_desktop():
    for path in (Path("/Applications/Claude.app"), Path.home() / "Applications/Claude.app"):
        try:
            info = plistlib.loads((path / "Contents/Info.plist").read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
        if isinstance(info, dict) and info.get("CFBundleIdentifier") == "com.anthropic.claudefordesktop":
            return path
    return None


def launch_claude_desktop(desktop, *, open_code=True):
    command = ["/usr/bin/open"]
    if not open_code:
        command.append("-g")
    command.extend(("-a", str(desktop)))
    if open_code:
        command.append("claude://code/new")
    try:
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError) as error:
        message = "Could not open Claude Code in Claude Desktop." if open_code else "Could not reopen Claude Desktop."
        raise OSError(message) from error


def desktop_profile(key, effort=""):
    if not gateway.SESSION_KEY.fullmatch(key):
        raise ValueError("Invalid desktop gateway key")
    profile = {
        "inferenceProvider": "gateway",
        "inferenceCredentialKind": "static",
        "inferenceGatewayBaseUrl": f"http://{gateway.HOST}:{gateway.DESKTOP_PORT}",
        "inferenceGatewayAuthScheme": "bearer",
        "inferenceGatewayApiKey": key,
        "alwaysStartWithDefaultModel": True,
    }
    if effort:
        profile["defaultModelEffort"] = effort
    return profile


def write_private_profile(destination, profile):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=".claude-gateway-",
                                         dir=destination.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(profile, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def rounded_pixels(root, fill, outline, radius, backdrop):
    """Draw a nine-slice rounded box; backdrop is a color or a function giving the color behind pixel (x, y)."""
    size = radius * 2 + 3
    image = tk.PhotoImage(master=root, width=size, height=size)
    center = (size - 1) / 2

    border, interior = map(rgb, (outline, fill))
    behind = backdrop if callable(backdrop) else lambda _x, _y, color=rgb(backdrop): color
    offsets = [max(abs(pixel - center) - (size / 2 - radius), 0) for pixel in range(size)]
    rows = []
    for y, dy in enumerate(offsets):
        colors = []
        for x, dx in enumerate(offsets):
            distance = math.hypot(dx, dy) - radius
            outer = min(1, max(0, 0.5 - distance))
            inner = min(1, max(0, -0.5 - distance))
            color = blend(blend(behind(x, y), border, outer), interior, inner)
            colors.append("#" + color.hex())
        rows.append("{" + " ".join(colors) + "}")
    image.put(" ".join(rows))
    return image


def rounded_box(root, size, fill, outline, radius, backdrop):
    """Draw a whole box the way ttk stretches rounded_pixels, so canvas boxes match the controls exactly."""
    width, height = size
    corners = rounded_pixels(root, fill, outline, radius, backdrop)
    image = tk.PhotoImage(master=root, width=width, height=height)
    image.put(outline, to=(0, 0, width, height))
    image.put(fill, to=(1, 1, width - 1, height - 1))
    edge, far = radius + 1, radius + 2
    for source_x, x in ((0, 0), (far, width - edge)):
        for source_y, y in ((0, 0), (far, height - edge)):
            image.tk.call(image, "copy", corners, "-from", source_x, source_y, source_x + edge, source_y + edge,
                          "-to", x, y)
    return image


def retina_image(root, path):
    """Load 2x artwork so that it stays sharp on Retina displays where Tk can.

    Photo images are drawn at one pixel per point, so subsampled 2x artwork looks soft and jagged. Aqua's
    nsimage type draws the full-resolution file through NSImage at the size of half its pixels.
    """
    try:
        image = tk.Image("nsimage", master=root, cnf={"source": str(path), "as": "file"})
    except tk.TclError:  # Tk without the Aqua nsimage image type
        return tk.PhotoImage(master=root, file=str(path)).subsample(2, 2)
    image.configure(width=image.width() // 2, height=image.height() // 2)
    return image


class WindowTheme:
    def __init__(self, root, titlebar_height=0):
        self.root = root
        self.titlebar_height = titlebar_height
        icons = ("key", "eye", "eye-slash", "play", "play-disabled", "stop", "stop-disabled",
                 "external", "external-disabled", "dropdown", "settings", "settings-hover")
        self.images = {
            name: tk.PhotoImage(master=root, file=str(ASSETS / f"{name}.png")).subsample(2, 2)
            for name in icons
        }
        self.images["gateway-brand"] = retina_image(root, ASSETS / "gateway-brand.png")
        self.images["background"] = tk.PhotoImage(master=root, file=str(ASSETS / "gateway-background.png"))
        self.backgrounds = []
        root.configure(background=BG)
        root.option_add("*TCombobox*Listbox.font", (FONT, TEXT_SIZE))
        root.option_add("*TCombobox*Listbox.background", FIELD)
        root.option_add("*TCombobox*Listbox.foreground", INK)
        root.option_add("*TCombobox*Listbox.selectBackground", SELECTION)
        root.option_add("*TCombobox*Listbox.selectForeground", INK)
        self.style = ttk.Style(root)
        self.style.theme_use("clam")
        primary = (PRIMARY, LINE)
        hover = (blend_color(PRIMARY, ACCENT, 0.32), ACCENT)
        # Controls over the window artwork take their corners from it; card controls sit on the card's fill.
        initialize = self.backdrop(INITIALIZE_BOUNDS)
        self.button("Primary", PRIMARY_INK, primary, hover, backdrop=PANEL)
        self.button("Initialize", PRIMARY_INK, primary, hover, backdrop=initialize)
        self.button("Secondary", MUTED, (FIELD, LINE), (PANEL, ACCENT), backdrop=initialize)
        self.button("CardSecondary", MUTED, (FIELD, LINE), (PANEL, ACCENT), backdrop=PANEL)
        self.button("Danger", DANGER_INK, (DANGER[0], LINE), (blend_color(DANGER[0], PRIMARY, 0.15), ACCENT),
                    backdrop=PANEL)
        self.button("Visibility", MUTED, (FIELD, FIELD), (PANEL, PANEL), radius=4, backdrop=FIELD, disabled=(FIELD, FIELD))
        self.style.layout("ExportLink.TButton", [("Button.focus", {
            "sticky": "nsew", "children": [("Button.label", {"sticky": "w"})],
        })])
        self.style.configure("ExportLink.TButton", background=BG, foreground=ACCENT, focuscolor=ACCENT,
                             padding=0, font=(FONT, 10, "underline"))
        # Keep clam's light button fill off the link; hovering only deepens the accent.
        self.style.map("ExportLink.TButton", foreground=[("pressed", PRIMARY), ("active", PRIMARY)],
                       background=[("pressed", BG), ("active", BG), ("disabled", BG)])
        self.style.element_create("Copilot.Combobox.downarrow", "image", self.images["dropdown"],
                                  width=25, sticky="")
        for name, bounds in PICKER_BOUNDS.items():
            self.combobox(name, self.backdrop(bounds))

    def backdrop(self, bounds, radius=RADIUS):
        """Return the colors of the window artwork behind the corners of a box placed at bounds."""
        image, size = self.images["background"], radius * 2 + 3
        left, top, width, height = bounds

        def color(x, y):
            x = left + x if x <= radius + 1 else left + width - size + x
            y = top + y if y <= radius + 1 else top + height - size + y
            x = min(max(x, 0), image.width() - 1)
            y = min(max(y + self.titlebar_height, 0), image.height() - 1)
            return bytes(image.get(x, y)[:3])
        return color

    def box(self, bounds, fill, outline):
        """Return a canvas image of a box with the controls' radius and border over the window artwork."""
        image = rounded_box(self.root, bounds[2:], fill, outline, RADIUS, self.backdrop(bounds))
        self.backgrounds.append(image)
        return image

    def surface(self, name, radius, resting, states, backdrop):
        default = rounded_pixels(self.root, *resting, radius, backdrop)
        images = [(state, rounded_pixels(self.root, *colors, radius, backdrop)) for state, colors in states]
        self.backgrounds.extend((default, *(image for _, image in images)))
        self.style.element_create(name, "image", default, *images, border=radius + 1, sticky="nsew")

    def button(self, name, foreground, resting, hover, *, radius=RADIUS, backdrop=BG, disabled=OFF):
        border = name + ".Button.surface"
        states = [("disabled", disabled), ("pressed", hover), ("active", hover),
                  ("focus", (resting[0], ACCENT))]
        self.surface(border, radius, resting, states, backdrop)
        style = name + ".TButton"
        self.style.layout(style, [(border, {
            "sticky": "nsew",
            "children": [("Button.padding", {
                "sticky": "nsew", "children": [("Button.label", {"sticky": ""})],
            })],
        })])
        self.style.configure(style, foreground=foreground, background=resting[0], anchor="center", padding=0,
                             font=(FONT, 11, "normal"))
        self.style.map(style, foreground=[("disabled", OFF_INK)])

    def combobox(self, name, backdrop):
        field = name + ".Combobox.field"
        self.surface(field, RADIUS, (FIELD, LINE),
                     [("disabled", (FIELD, DISABLED_LINE)), ("focus", (FIELD, ACCENT))], backdrop)
        style = name + ".TCombobox"
        self.style.layout(style, [(field, {
            "sticky": "nsew", "children": [
                ("Copilot.Combobox.downarrow", {"side": "right", "sticky": ""}),
                ("Combobox.padding", {
                    "sticky": "nsew", "children": [("Combobox.textarea", {"sticky": "nsew"})],
                }),
            ],
        })])
        self.style.configure(style, foreground=INK, fieldbackground=FIELD,
                             selectforeground=INK, selectbackground=FIELD, padding=(13, 0, 0, 0))
        self.style.map(style, foreground=[("disabled", DIM)],
                       fieldbackground=[("readonly", FIELD), ("disabled", FIELD)])


class ControlPanel:
    def __init__(self, root):
        self.root = root
        self.token = tk.StringVar(root)
        self.model = tk.StringVar(root, AUTO_MODEL)
        self.effort = tk.StringVar(root, AUTO_EFFORT)
        self.catalog = {}
        self.events = queue.Queue()
        self.initializing = False
        self.syncing_desktop = False
        self.process = None
        self.session = None
        self.state = "idle"
        self.active_effort = ""
        self.active_endpoint = ""
        self.active_key = ""
        self.token_error = False
        self.closing = False
        self.pending_reset = False
        self.desktop_items_shown = True
        self.stop_deadline = None
        self.create_window()
        if apply_window_appearance is not None:
            root.after_idle(apply_window_appearance)
        saved_token = ""
        try:
            saved_token = token_store.load_token()
            if saved_token:
                self.token.set(saved_token)
        except (OSError, ValueError):
            self.note("Could not read your saved token. Enter it again to initialize.", True)
        self.token.trace_add("write", self.token_changed)
        self.sync_buttons()
        if saved_token:
            # A token saved on this Mac was validated before, so initialize it right away.
            root.after_idle(self.initialize)
        root.protocol("WM_DELETE_WINDOW", self.close)
        if sys.platform == "darwin":
            root.createcommand("::tk::mac::Quit", self.close)
        root.after(75, self.poll)

    @staticmethod
    def extend_under_titlebar(root):
        """Draw the window background under a transparent macOS title bar; return the bar's height."""
        if sys.platform != "darwin":
            return 0
        root.update_idletasks()
        inset = root.winfo_rooty() - root.winfo_y()
        try:
            mask = root.wm_attributes("-stylemask")
            if "fullsizecontentview" not in mask:
                root.wm_attributes("-stylemask", (*mask, "fullsizecontentview"))
        except tk.TclError:  # Tk 8.6 cannot extend content under the title bar.
            return 0
        return max(inset, 0)

    def create_window(self):
        root = self.root
        root.title("Claude Copilot")
        root.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}")
        root.resizable(False, False)
        height = WINDOW_HEIGHT + self.extend_under_titlebar(root)
        x = max((root.winfo_screenwidth() - WINDOW_WIDTH) // 2, 0)
        y = max((root.winfo_screenheight() - height) // 2, 0)
        root.geometry(f"{WINDOW_WIDTH}x{height}+{x}+{y}")
        titlebar_height = height - WINDOW_HEIGHT
        self.theme = WindowTheme(root, titlebar_height)
        images = self.theme.images

        menu = tk.Menu(root)
        settings = tk.Menu(menu, tearoff=False)
        settings.add_command(label=SETUP_DESKTOP_LABEL, command=self.setup_desktop)
        settings.add_command(label=EXPORT_DESKTOP_LABEL, command=self.export_desktop_profile)
        settings.add_separator()
        settings.add_command(label=RESET_LABEL, command=self.reset)
        settings.add_separator()
        settings.add_command(label=HELP_LABEL, command=self.show_help)
        menu.add_cascade(label="Settings", menu=settings)
        root.configure(menu=menu)
        self.settings_menu = settings

        # The title bar strip and the content surface show adjacent slices of one background image.
        if titlebar_height:
            titlebar = tk.Canvas(root, height=titlebar_height, bg=BG, highlightthickness=0, borderwidth=0)
            titlebar.pack(fill="x")
            titlebar.create_image(0, 0, image=images["background"], anchor="nw")
        surface = tk.Canvas(root, bg=BG, highlightthickness=0, borderwidth=0)
        surface.pack(fill="both", expand=True)
        self.surface = surface
        surface.create_image(0, -titlebar_height, image=images["background"], anchor="nw")
        surface.create_image(CONTENT_LEFT, 34, image=images["gateway-brand"], anchor="w")
        self.create_settings_button(surface, images)

        initialize_left = INITIALIZE_BOUNDS[0]
        self.canvas_label(CONTENT_LEFT, 84, "GitHub Token", 10, MUTED)
        self.create_token_field(surface, images, initialize_left - 10, TOKEN_TOP)

        self.initialize_button = ttk.Button(surface, text="Initialize", style="Initialize.TButton",
                                           command=self.initialize)
        self.initialize_button.place(**dict(zip(("x", "y", "width", "height"), INITIALIZE_BOUNDS)))

        self.canvas_label(CONTENT_LEFT, 152, "Default Model", 10, MUTED)
        self.canvas_label(CONTENT_LEFT, 220, "Reasoning Effort", 10, MUTED)
        self.model_entry = ttk.Combobox(surface, textvariable=self.model, values=(AUTO_MODEL,),
                                        font=(FONT, TEXT_SIZE), state="readonly", style="Model.TCombobox")
        self.model_entry.bind("<<ComboboxSelected>>", self.sync_effort_options)
        self.model_hint = tk.Label(surface, text="Initialize to load models", bg=FIELD, fg=DIM,
                                   font=(FONT, 9), bd=0, padx=0, pady=0)
        self.effort_entry = ttk.Combobox(surface, textvariable=self.effort,
                                         values=(AUTO_EFFORT,),
                                         font=(FONT, TEXT_SIZE), state="readonly", style="Effort.TCombobox")
        self.effort_entry.bind("<<ComboboxSelected>>", lambda _event: self.sync_gateway_card())
        for picker, name in ((self.model_entry, "Model"), (self.effort_entry, "Effort")):
            picker.place(**dict(zip(("x", "y", "width", "height"), PICKER_BOUNDS[name])))
            picker.bind("<Left>", lambda event: self.cycle_picker(event.widget, -1))
            picker.bind("<Right>", lambda event: self.cycle_picker(event.widget, 1))

        self.feedback_font = tkfont.Font(root=root, family=FONT, size=10)
        self.feedback = surface.create_text(CONTENT_LEFT, 284, anchor="nw", width=FORM_WIDTH,
                                            justify="left", font=self.feedback_font)
        self.feedback_circle = surface.create_oval(41, 286, 53, 298, width=1.3, state="hidden")
        surface.create_line(47, 289, 47, 293, fill=ERROR, width=1.4, capstyle="round", tags="feedback-error")
        surface.create_oval(46.4, 294.6, 47.6, 295.8, fill=ERROR, outline="", tags="feedback-error")
        surface.create_line(44, 292, 46, 294, 50, 290, fill=SUCCESS, width=1.4,
                            capstyle="round", joinstyle="round", tags="feedback-success")
        self.desktop_link = ttk.Button(surface, style="ExportLink.TButton", cursor="hand2")
        self.desktop_link.bind("<Return>", lambda _event: self.desktop_link.invoke())
        self.create_gateway_card()
        version = app_version()
        # Bottom-aligned with the gateway card, like the version on the installer window.
        self.version_label = surface.create_text(CONTENT_LEFT, CARD_BOTTOM, fill=DIM, font=(FONT, 9), anchor="sw",
                                                 text=f"Version {version}" if version else "")
        self.note("Initialize to validate and save your GitHub token on this Mac.")

    def show_help(self):
        messagebox.showinfo(HELP_TITLE, HELP_TEXT, parent=self.root)

    def create_settings_button(self, surface, images):
        """Put a gear in the top-right corner that opens the menu bar's Settings menu."""
        right, middle, half = CONTENT_RIGHT, 34, SETTINGS_SIZE // 2
        self.settings_bounds = (right - SETTINGS_SIZE, middle - half, right, middle + half)
        backdrop = self.theme.box((right - SETTINGS_SIZE, middle - half, SETTINGS_SIZE, SETTINGS_SIZE), PANEL, LINE)
        self.settings_backdrop = surface.create_image(right - SETTINGS_SIZE, middle - half, image=backdrop,
                                                      anchor="nw", state="hidden")
        # The padded icon is the whole hit area; the backdrop is shown as "disabled" so it is never picked.
        self.settings_icon = surface.create_image(right - half, middle, image=images["settings"])
        surface.tag_bind(self.settings_icon, "<Enter>", lambda _event: self.hover_settings(True))
        surface.tag_bind(self.settings_icon, "<Leave>", lambda _event: self.hover_settings(False))
        surface.tag_bind(self.settings_icon, "<Button-1>", lambda _event: self.show_settings_menu())

    def hover_settings(self, active):
        self.surface.itemconfigure(self.settings_backdrop, state="disabled" if active else "hidden")
        self.surface.itemconfigure(self.settings_icon,
                                   image=self.theme.images["settings-hover" if active else "settings"])

    def show_settings_menu(self):
        surface, menu = self.surface, self.settings_menu
        left, top, right, bottom = self.settings_bounds
        origin_x, origin_y = surface.winfo_rootx(), surface.winfo_rooty()
        self.hover_settings(True)
        try:
            # Right-align the menu with the gear so it opens over the window.
            menu.tk_popup(origin_x + right - menu.winfo_reqwidth(), origin_y + bottom + 4)
        finally:
            menu.grab_release()
        # Aqua tracks the menu until it closes; afterwards, match the hover to where the pointer ended up.
        pointer_x, pointer_y = self.root.winfo_pointerxy()
        self.hover_settings(left <= pointer_x - origin_x < right and top <= pointer_y - origin_y < bottom)

    def create_gateway_card(self):
        surface = self.surface
        left, right = CARD_LEFT + 16, CONTENT_RIGHT - 16
        card = self.theme.box((CARD_LEFT, CARD_TOP, CONTENT_RIGHT - CARD_LEFT, CARD_BOTTOM - CARD_TOP), PANEL, LINE)
        self.status_card = surface.create_image(CARD_LEFT, CARD_TOP, image=card, anchor="nw")
        self.canvas_label(left, 100, "GATEWAY", 9, DIM)
        self.status_halo = surface.create_oval(left - 3, 117, left + 11, 131,
                                               fill=blend_color(PANEL, SUCCESS, 0.18), outline="", state="hidden")
        self.status_dot = surface.create_oval(left, 120, left + 8, 128, fill=DIM, outline="")
        self.state_label = surface.create_text(left + 17, 124, text="", fill=INK,
                                               font=(FONT, 15, "bold"), anchor="w")
        self.state_subtitle = self.canvas_label(left, 146, "", 10, DIM)
        surface.create_line(left, 165, right, 165, fill=CARD_LINE)
        self.gateway_value_font = tkfont.Font(root=self.root, family=FONT, size=10)
        self.gateway_values = {}
        for name, y in (("Model", 182), ("Effort", 204), ("Endpoint", 226)):
            self.canvas_label(left, y, name, 10, DIM)
            self.gateway_values[name.lower()] = surface.create_text(
                right, y, text="—", fill=MUTED, font=self.gateway_value_font, anchor="e")

        self.start_button = ttk.Button(surface, text="  Start", style="Primary.TButton", compound="left",
                                      command=self.toggle_gateway)
        self.start_button.place(x=left, y=260, width=right - left, height=BUTTON_HEIGHT)
        self.open_button = ttk.Button(surface, text="  Reopen Claude Code", style="CardSecondary.TButton",
                                     compound="left", command=self.open_claude)
        self.open_button.place(x=left, y=302, width=right - left, height=BUTTON_HEIGHT)

    def canvas_label(self, x, y, text, size=TEXT_SIZE, color=INK):
        return self.surface.create_text(x, y, text=text, fill=color, font=(FONT, size), anchor="w")

    @staticmethod
    def cycle_picker(picker, direction):
        if picker.instate(("!disabled",)):
            count = len(picker.cget("values"))
            picker.current((picker.current() + direction) % count)
            picker.event_generate("<<ComboboxSelected>>")
        return "break"

    def create_token_field(self, surface, images, right, top):
        bounds = (CONTENT_LEFT, top, right - CONTENT_LEFT, BUTTON_HEIGHT)
        self.token_borders = {outline: self.theme.box(bounds, FIELD, outline)
                              for outline in (LINE, ACCENT, ERROR, DISABLED_LINE)}
        self.token_border = surface.create_image(CONTENT_LEFT, top, image=self.token_borders[LINE], anchor="nw")
        surface.create_image(CONTENT_LEFT + 19, top + 17, image=images["key"])
        separator = CONTENT_LEFT + 38
        surface.create_line(separator, top + 9, separator, top + 25, fill=LINE)
        entry_left = separator + 10
        eye_left = right - 35
        self.token_text_bounds = {"x": entry_left, "y": top + 4, "width": eye_left - entry_left - 7, "height": 26}
        self.token_entry = tk.Entry(surface, textvariable=self.token, show="•", font=(FONT, TEXT_SIZE), bd=0,
                                    bg=FIELD, fg=INK, insertbackground=INK, highlightthickness=0,
                                    relief="flat", disabledbackground=FIELD, disabledforeground=DIM,
                                    selectbackground=SELECTION, selectforeground=INK)
        self.token_entry.place(**self.token_text_bounds)
        self.token_hint = tk.Label(surface, text="Enter your GitHub token", bg=FIELD, fg=DIM, padx=0, pady=0,
                                   anchor="w", font=(FONT, TEXT_SIZE))
        self.token_hint.bind("<Button-1>", lambda _event: self.token_entry.focus_set())
        self.token_entry.bind("<FocusIn>", self.sync_token_field)
        self.token_entry.bind("<FocusOut>", self.sync_token_field)
        self.token.trace_add("write", self.sync_token_field)
        self.eye_button = ttk.Button(surface, text="Show Token", image=images["eye"], style="Visibility.TButton",
                                     command=self.toggle_token)
        self.eye_button.place(x=eye_left, y=top + 4, width=29, height=26)
        self.sync_token_field()

    def sync_token_field(self, *_):
        focused = self.root.focus_get() is self.token_entry
        disabled = self.token_entry.cget("state") == "disabled"
        outline = ERROR if self.token_error else DISABLED_LINE if disabled else ACCENT if focused else LINE
        self.surface.itemconfigure(self.token_border, image=self.token_borders[outline])
        if not focused and not self.token.get():
            self.token_hint.place(**self.token_text_bounds)
        else:
            self.token_hint.place_forget()

    def mask_token(self, visible=False):
        self.token_entry.configure(show="" if visible else "•")
        self.eye_button.configure(text="Hide Token" if visible else "Show Token",
                                  image=self.theme.images["eye-slash" if visible else "eye"])

    def toggle_token(self):
        self.mask_token(visible=bool(self.token_entry.cget("show")))

    def note(self, text, error=False, *, success=False, link=None):
        surface = self.surface
        icon = error or success
        inset = 24 if icon else 0
        surface.coords(self.feedback, CONTENT_LEFT + inset, 284)
        surface.itemconfigure(self.feedback, text=text, fill=ERROR if error else MUTED, width=FORM_WIDTH - inset)
        surface.itemconfigure(self.feedback_circle, outline=ERROR if error else SUCCESS,
                              state="normal" if icon else "hidden")
        surface.itemconfigure("feedback-error", state="normal" if error else "hidden")
        surface.itemconfigure("feedback-success", state="normal" if success and not error else "hidden")
        surface.itemconfigure(self.version_label, state="normal")
        if link is None:
            self.desktop_link.place_forget()
            return
        action = self.setup_desktop if link == "setup" else self.export_desktop_profile
        self.desktop_link.configure(text=DESKTOP_LINKS[link], command=action)
        _, top, right, bottom = surface.bbox(self.feedback)
        link_x = right + 8
        if (bottom - top <= self.feedback_font.metrics("linespace") + 2
                and link_x + self.desktop_link.winfo_reqwidth() <= CONTENT_LEFT + FORM_WIDTH):
            self.desktop_link.place(x=link_x, y=top)
        else:
            self.desktop_link.place(x=CONTENT_LEFT + inset, y=bottom + 3)
            # A link under a wrapped message can reach the version label; the message matters more.
            version_top = (surface.bbox(self.version_label) or (0, CARD_BOTTOM))[1]
            if bottom + 3 + self.desktop_link.winfo_reqheight() > version_top:
                surface.itemconfigure(self.version_label, state="hidden")

    def sync_buttons(self):
        available = not self.syncing_desktop and not self.closing
        editing = available and self.state == "idle" and self.process is None and not self.initializing
        can_start = editing and bool(self.catalog)
        running = available and self.state == "running"
        stop_mode = self.state != "idle"
        stoppable = available and self.state in ("starting", "running")
        self.token_entry.configure(state="normal" if editing else "disabled")
        self.sync_token_field()
        for option in (self.model_entry, self.effort_entry):
            option.configure(state="readonly" if can_start else "disabled")
        if not self.catalog:
            self.model_hint.place(x=CONTENT_LEFT + FORM_WIDTH - 32, y=183, anchor="e")
        else:
            self.model_hint.place_forget()
        self.initialize_button.configure(state="normal" if editing else "disabled",
                                         style="Secondary.TButton" if can_start else "Initialize.TButton",
                                         text="Initializing…" if self.initializing else "Initialize")
        self.eye_button.configure(state="normal" if editing else "disabled")
        images = self.theme.images
        enabled = stoppable if stop_mode else can_start
        icon = "stop" if stop_mode else "play"
        self.start_button.configure(state="normal" if enabled else "disabled",
                                    text="  Stop" if stop_mode else "  Start",
                                    style="Danger.TButton" if stop_mode else "Primary.TButton",
                                    image=images[icon if enabled else f"{icon}-disabled"])
        self.open_button.configure(state="normal" if running else "disabled",
                                   image=images["external" if running else "external-disabled"])
        self.sync_settings_menu(available and not self.initializing and self.state in ("idle", "running"))
        self.sync_gateway_card()

    def sync_settings_menu(self, settled):
        menu = self.settings_menu
        initialized = bool(self.catalog)
        if initialized != self.desktop_items_shown:
            # The Claude Desktop options need an initialized token, so only list them once there is one.
            if initialized:
                menu.insert_command(0, label=SETUP_DESKTOP_LABEL, command=self.setup_desktop)
                menu.insert_command(1, label=EXPORT_DESKTOP_LABEL, command=self.export_desktop_profile)
                menu.insert_separator(2)
            else:
                menu.delete(0, 2)
            self.desktop_items_shown = initialized
        if initialized:
            for label in (SETUP_DESKTOP_LABEL, EXPORT_DESKTOP_LABEL):
                menu.entryconfigure(label, state="normal" if settled else "disabled")
        menu.entryconfigure(RESET_LABEL, state="normal" if settled else "disabled")

    def selected_model(self):
        return self.model.get() if self.catalog else ""

    def sync_gateway_card(self):
        labels = {
            "starting": ("Starting", "Opening the local endpoint", ACCENT),
            "running": ("Running", "Keep this window open", SUCCESS),
            "stopping": ("Stopping", "Closing the local endpoint", ACCENT),
        }
        if self.initializing:
            label, subtitle, color = "Initializing", "Validating your GitHub token", ACCENT
        elif self.state != "idle":
            label, subtitle, color = labels[self.state]
        elif self.catalog:
            label, subtitle, color = "Ready", "Start the local gateway", ACCENT
        else:
            label, subtitle, color = "Not initialized", "Validate a token to get started", DIM
        surface = self.surface
        surface.itemconfigure(self.state_label, text=label)
        surface.itemconfigure(self.state_subtitle, text=subtitle)
        surface.itemconfigure(self.status_dot, fill=color)
        surface.itemconfigure(self.status_halo, state="normal" if self.state == "running" else "hidden")

        model = self.selected_model()
        effort = self.effort.get() if model else ""
        if self.active_endpoint:
            effort = EFFORT_LABELS.get(self.active_effort, AUTO_EFFORT)
        for name, value in (("model", model), ("effort", effort), ("endpoint", self.active_endpoint)):
            surface.itemconfigure(self.gateway_values[name], text=self.fit_gateway_value(value) if value else "—")

    def fit_gateway_value(self, value):
        if self.gateway_value_font.measure(value) <= 135:
            return value
        while self.gateway_value_font.measure(f"{value}…") > 135:
            value = value[:-1]
        return f"{value}…"

    def toggle_gateway(self):
        if self.state == "idle":
            self.start()
        else:
            self.stop()

    def reset(self):
        if self.syncing_desktop or self.closing or self.initializing or self.state not in ("idle", "running"):
            return
        running = self.state == "running"
        detail = "This removes the GitHub token saved on this Mac and clears the model list."
        if running:
            detail += " The gateway will stop."
        if not messagebox.askokcancel("Reset Claude Copilot", "Reset Claude Copilot?", detail=detail,
                                      icon="warning", parent=self.root):
            return
        try:
            token_store.delete_token()
        except (OSError, ValueError):
            self.note("Could not remove your saved token.", True)
            return
        if running:
            self.pending_reset = True
            self.stop()
        else:
            self.finish_reset()

    def finish_reset(self):
        self.pending_reset = False
        self.token.set("")
        self.token_error = False
        self.clear_catalog()
        self.mask_token()
        self.sync_token_field()
        self.note("Reset. Enter a GitHub token and click Initialize.")
        self.sync_buttons()

    def remember_token(self, message):
        token = self.token.get().strip()
        try:
            saved = token_store.load_token()
        except (OSError, ValueError):
            saved = ""
        try:
            if saved != token:
                token_store.save_token(token)
        except (OSError, ValueError):
            self.note(f"{message} Could not save your token on this Mac.", True)
            return
        self.note(message, success=True)

    def token_changed(self, *_):
        needs_initialization = self.token_error or bool(self.catalog)
        self.token_error = False
        if self.catalog:
            self.clear_catalog()
            self.sync_buttons()
        if needs_initialization:
            self.note("Token changed. Click Initialize to validate it and reload models.")

    def clear_catalog(self):
        self.catalog = {}
        self.model.set(AUTO_MODEL)
        self.model_entry.configure(values=(AUTO_MODEL,))
        self.sync_effort_options()

    def sync_effort_options(self, event=None):
        model = self.selected_model()
        levels = self.catalog[model].effort_levels if model else ()
        values = (AUTO_EFFORT, *(EFFORT_LABELS[level] for level in levels))
        self.effort_entry.configure(values=values)
        supported = self.effort.get() in values
        if not supported:
            self.effort.set(AUTO_EFFORT)
        if event is not None:
            if not supported:
                self.note("Effort reset to Auto. This model does not support the previous level.")
            self.sync_gateway_card()
        return supported

    def credentials(self):
        self.mask_token()
        token = self.token.get().strip()
        if len(token) > 512 or not gateway.PAT.fullmatch(token):
            self.token_error = True
            self.sync_token_field()
            self.note("Enter a fine-grained GitHub token with Copilot Requests permission.", True)
            self.token_entry.focus_set()
            return None
        return token

    def initialize(self):
        if self.initializing or self.closing or self.state != "idle" or self.process is not None:
            return
        token = self.credentials()
        if token is None:
            return
        self.token_error = False
        self.sync_token_field()
        self.initializing = True
        self.note("Validating your GitHub token and loading Copilot models…")
        self.sync_buttons()
        threading.Thread(target=self.perform_initialize, args=(token,), daemon=True).start()

    def perform_initialize(self, token):
        try:
            models = gateway.load_model_catalog(token, str(uuid.uuid4()))
            self.events.put(("initialize", (token, models), None))
        except (gateway.GatewayError, gateway.TransportFailure) as error:
            self.events.put(("initialize", (token, None), str(error)))
        except gateway.IO_ERRORS:
            self.events.put(("initialize", (token, None), "Could not reach GitHub Copilot. Try Initialize again."))

    def start(self):
        if self.state != "idle" or self.process is not None or self.initializing or self.closing:
            return
        if not self.catalog:
            self.note("Click Initialize before starting the gateway.", True)
            return
        self.mask_token()
        token = self.token.get().strip()
        request = {
            "token": token,
            "model": self.selected_model(),
            "effort": EFFORT_VALUES.get(self.effort.get(), ""),
            "desktop": True,
            "models": {model_id: asdict(entry) for model_id, entry in self.catalog.items()},
        }
        try:
            payload = json.dumps(request, ensure_ascii=False, separators=(",", ":")) + "\n"
            if len(payload.encode("utf-8")) > gateway.MAX_WORKER_REQUEST:
                raise ValueError("Gateway configuration exceeds the worker request limit")
        except ValueError:
            self.note("Could not prepare the gateway configuration. Try Initialize again.", True)
            return
        self.state = "starting"
        self.active_key = gateway.desktop_key(token)
        self.note("Starting the local gateway…")
        try:
            self.session = tempfile.TemporaryDirectory(prefix="claude-copilot-ui-")
            env = os.environ.copy()
            env.pop("COPILOT_GITHUB_TOKEN", None)
            self.process = subprocess.Popen(
                [sys.executable, "-I", "-B", str(CORE), "--gateway-worker", self.session.name],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                encoding="utf-8", env=env,
            )
            threading.Thread(target=self.read_worker, args=(self.process,), daemon=True).start()
            self.process.stdin.write(payload)
            self.process.stdin.flush()
        except OSError:
            if self.process is not None:
                self.stop()
            else:
                self.release_session()
                self.state = "idle"
            self.note("Could not start the local gateway.", True)
        self.sync_buttons()

    def read_worker(self, process):
        try:
            message = json.loads(process.stdout.readline())
            if not isinstance(message, dict):
                raise ValueError("Expected worker state")
        except (OSError, ValueError):
            message = {"type": "error", "message": "The gateway process could not start."}
        self.events.put(("worker", process, message))

    def open_claude(self):
        if self.state != "running" or self.syncing_desktop or self.closing:
            return
        if claude_desktop_running is not None and quit_claude_desktop is not None:
            # Reopening also brings Claude Desktop's default effort in line with the gateway.
            self.sync_desktop()
            return
        try:
            desktop = find_claude_desktop()
            if desktop is None:
                raise ValueError("Claude Desktop was not found. Move Claude.app to Applications.")
            launch_claude_desktop(desktop)
            if self.active_effort:
                self.note(f"Opened Claude Code. The gateway applies {EFFORT_LABELS[self.active_effort]} effort where supported.",
                          success=True)
            else:
                self.note("Opened Claude Code. Keep the gateway running while you use it.", success=True)
        except (ValueError, OSError) as error:
            self.note(str(error), True)

    def sync_desktop(self, *, open_code=True):
        if self.state != "running" or self.process is None or self.syncing_desktop or self.closing:
            return
        desktop = find_claude_desktop()
        if desktop is None:
            if open_code:
                self.note("Claude Desktop was not found. Move Claude.app to Applications.", True)
            return
        if claude_desktop_running is None or quit_claude_desktop is None:
            if open_code:
                self.note("Use the installed macOS app to sync Claude Desktop.", True)
            return
        self.syncing_desktop = True
        if open_code:
            self.note("Syncing the default effort and reopening Claude Code…")
        else:
            self.note("Gateway running. Restart Claude Desktop to apply the selected settings.")
        self.sync_buttons()
        if not open_code:
            confirmed = messagebox.askyesno(
                "Restart Claude Desktop",
                "Restart Claude Desktop now to apply the selected model and reasoning effort to new sessions?",
                detail="The gateway will keep running if you choose to restart later.",
                default="no", parent=self.root,
            )
            if not confirmed or self.closing:
                self.syncing_desktop = False
                self.note("Gateway running. Claude Desktop restart postponed.")
                if self.closing:
                    self.stop()
                self.sync_buttons()
                return
            self.note("Gateway running. Applying settings and restarting Claude Desktop…")
        threading.Thread(target=self.perform_desktop_sync,
                         args=(desktop, self.process, self.active_effort, self.active_key, open_code),
                         daemon=True).start()

    @staticmethod
    def quit_desktop(desktop):
        try:
            quit_claude_desktop(str(desktop))
        except OSError as error:
            raise DesktopSyncError(str(error)) from error

    def perform_desktop_sync(self, desktop, process, effort, key, open_code):
        link = None
        try:
            changed = sync_desktop_effort(
                effort, is_running=claude_desktop_running, quit_desktop=lambda: self.quit_desktop(desktop),
                reopen=lambda: launch_claude_desktop(desktop, open_code=open_code),
                gateway_ready=lambda: self.process is process and process.poll() is None,
                open_code=open_code,
                restart=not open_code,
                key=key,
            )
        except DesktopSyncError as error:
            message = str(error) if open_code else f"Gateway running. Effort sync failed. {error}"
            failed = True
            link = "setup" if isinstance(error, DesktopProfileRequired) else None
        else:
            effort_label = EFFORT_LABELS.get(effort, AUTO_EFFORT)
            if open_code:
                action = "Synced" if changed else "Already using"
                message = f"{action} {effort_label} effort. Opened Claude Code."
            else:
                message = f"Gateway running. Claude Desktop reopened with {effort_label} effort."
            failed = False
        self.events.put(("desktop-sync", message, (failed, link)))

    def desktop_settings(self):
        """Build the Claude Desktop profile from the initialized token; the gateway need not be running."""
        if not self.catalog:
            return None
        if self.state == "running":
            return desktop_profile(self.active_key, self.active_effort)
        return desktop_profile(gateway.desktop_key(self.token.get().strip()), EFFORT_VALUES.get(self.effort.get(), ""))

    def setup_desktop(self):
        if self.syncing_desktop or self.closing or self.initializing or self.state not in ("idle", "running"):
            return
        try:
            profile = self.desktop_settings()
        except ValueError:
            profile = None
        if profile is None:
            self.note("Click Initialize before setting up Claude Desktop.", True)
            return
        desktop = find_claude_desktop()
        if desktop is None:
            self.note("Claude Desktop was not found. Move Claude.app to Applications.", True, link="export")
            return
        if claude_desktop_running is None or quit_claude_desktop is None:
            self.note("Use the installed macOS app to set up Claude Desktop.", True, link="export")
            return
        process = self.process if self.state == "running" else None
        detail = ("Claude Desktop will reopen in Claude Code." if process is not None
                  else "Claude Desktop will reopen. Click Start before using Claude Code.")
        switch_from_sign_in = desktop_sign_in_chosen()
        if switch_from_sign_in:
            if not messagebox.askyesno(
                SETUP_DESKTOP_LABEL,
                "Claude Desktop is set to sign in with Claude.ai. Switch it to third-party inference "
                "through the Claude Copilot gateway?",
                detail="You can switch back to Claude.ai sign-in in Claude Desktop later. " + detail,
                default="no", parent=self.root,
            ):
                self.note("Claude Desktop setup postponed.", link="setup")
                return
        elif claude_desktop_running() and not messagebox.askyesno(
            SETUP_DESKTOP_LABEL,
            "Restart Claude Desktop now to apply the Claude Copilot gateway configuration?",
            detail=detail, default="yes", parent=self.root,
        ):
            self.note("Claude Desktop setup postponed.", link="setup")
            return
        self.syncing_desktop = True
        self.note("Setting up Claude Desktop…")
        self.sync_buttons()
        threading.Thread(target=self.perform_desktop_setup, args=(desktop, process, profile, switch_from_sign_in),
                         daemon=True).start()

    def perform_desktop_setup(self, desktop, process, profile, switch_from_sign_in=False):
        link = None
        running = process is not None
        try:
            install_desktop_profile(
                profile, is_running=claude_desktop_running, quit_desktop=lambda: self.quit_desktop(desktop),
                reopen=lambda: launch_claude_desktop(desktop, open_code=running),
                gateway_ready=(lambda: self.process is process and process.poll() is None) if running else None,
                switch_from_sign_in=switch_from_sign_in,
            )
            message = ("Claude Desktop now uses the gateway. Opened Claude Code." if running
                       else "Claude Desktop now uses the gateway. Click Start to use it in Claude Code.")
            failed = False
        except DesktopSyncError as error:
            message, failed = str(error), True
            link = "export" if isinstance(error, DesktopSetupRequired) else "setup"
        self.events.put(("desktop-sync", message, (failed, link)))

    def export_desktop_profile(self):
        try:
            profile = self.desktop_settings()
        except ValueError:
            profile = None
        if profile is None:
            self.note("Click Initialize before exporting the Claude Desktop configuration.", True)
            return
        destination = filedialog.asksaveasfilename(
            parent=self.root, title="Export Claude Desktop Configuration",
            initialfile="Claude Copilot Gateway.json", defaultextension=".json",
            filetypes=[("JSON Configuration", "*.json")],
        )
        if not destination:
            return
        try:
            write_private_profile(Path(destination), profile)
            self.note("Exported. In Claude Desktop, import and apply it in Configure Third-Party Inference.")
        except (ValueError, OSError):
            self.note("Could not export the configuration. Check the save location.", True, link="export")

    def stop(self):
        if self.process is None or self.state == "stopping" or self.syncing_desktop:
            return
        self.state = "stopping"
        self.stop_deadline = time.monotonic() + 0.8
        self.note("Stopping the local gateway…")
        try:
            self.process.stdin.close()
        except OSError:
            pass
        self.sync_buttons()

    def release_session(self):
        if self.process is not None:
            for stream in (self.process.stdin, self.process.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
            self.process = None
        if self.session is not None:
            self.session.cleanup()
            self.session = None

    def close(self):
        self.closing = True
        if self.syncing_desktop:
            return
        if self.process is not None:
            self.stop()
        else:
            self.root.destroy()

    def poll(self):
        while True:
            try:
                event, result, details = self.events.get_nowait()
            except queue.Empty:
                break
            if event == "worker":
                if result is not self.process or self.state != "starting":
                    continue
                if details.get("type") == "ready":
                    self.state = "running"
                    self.active_effort = details.get("effort", "")
                    self.active_endpoint = details["base_url"].removeprefix("http://")
                    self.note("Gateway running.", success=True)
                    self.sync_desktop(open_code=False)
                else:
                    self.state = "idle"
                    self.note(details.get("message", "The gateway process could not start."), True)
            elif event == "initialize":
                self.initializing = False
                token, models = result
                if token != self.token.get().strip():
                    self.note("Token changed. Click Initialize to validate it and reload models.")
                elif details:
                    self.clear_catalog()
                    self.token_error = True
                    self.sync_token_field()
                    self.note(details, True)
                else:
                    self.catalog = models
                    self.model_entry.configure(values=tuple(models))
                    if self.model.get() not in models:
                        self.model.set(gateway.select_model(models))
                    message = f"Initialized. {len(models)} Claude models available."
                    if not self.sync_effort_options():
                        message += " Effort reset to Auto because the model does not support the previous level."
                    self.remember_token(message)
            elif event == "desktop-sync":
                self.syncing_desktop = False
                failed, link = details
                self.note(result, failed, success=not failed, link=None if self.closing else link)
                if self.closing:
                    self.stop()
            self.sync_buttons()

        if self.process is not None:
            if self.process.poll() is not None and self.state != "starting":
                previous = self.state
                self.release_session()
                self.state = "idle"
                self.active_effort = ""
                self.active_endpoint = ""
                self.active_key = ""
                if previous == "stopping":
                    self.note("The local gateway has stopped.")
                elif previous == "running":
                    self.note("The local gateway exited unexpectedly.", True)
                if self.pending_reset:
                    self.finish_reset()
                self.sync_buttons()
            elif self.state == "stopping" and time.monotonic() >= self.stop_deadline:
                self.process.kill()
                self.stop_deadline = time.monotonic() + 1

        if self.closing and self.process is None and not self.syncing_desktop:
            self.root.destroy()
            return
        self.root.after(75, self.poll)


def main():
    root = tk.Tk()
    ControlPanel(root)
    root.mainloop()


if __name__ == "__main__":
    main()
