# Claude Copilot

Claude Copilot is a macOS control panel that forwards Claude Code model requests to GitHub Copilot through a local gateway. It is an independent project; neither GitHub nor Anthropic supports this integration.

## Download and install

- **Releases**: download `Claude-Copilot-<version>.dmg` (with its `.sha256` checksum file) from the repository's Releases page.
- **Latest build**: open the most recent successful **Build macOS app** run on the Actions page and download the `Claude-Copilot-macOS` artifact.

Open the DMG, drag **Claude Copilot** to Applications, and launch it from Applications. Releases with an ad hoc signed app include first-launch steps in their release notes.

Releases built without a Developer ID certificate and Actions development builds are ad hoc signed. If you have confirmed that the download comes from a trusted source and has not been tampered with, open **System Settings → Privacy & Security** after macOS blocks the first launch and click **Open Anyway**.

## Usage

Enter a GitHub fine-grained PAT with the **Copilot Requests** permission, click **Initialize** to verify the credential and load the models, choose a model and reasoning effort, then click **Start**.

The first time you use it with Claude Desktop, initialize your token and choose **Set Up Claude Desktop** in **Settings**; the gateway does not need to be running. The app writes the gateway configuration to Claude Desktop's third-party inference configuration library, makes it the active configuration, and restarts Claude Desktop (into Claude Code if the gateway is running). If Claude Desktop has not switched to third-party inference yet, select third-party inference in Claude Desktop once first, or use **Export Claude Desktop Configuration…** to export the JSON and import it manually under **Developer → Configure Third-Party Inference**. The exported JSON contains the local gateway key, so keep it outside the repository. Keep the gateway running while you use it.

## Project layout

```
.github/workflows/build.yml   CI: runs the tests and builds the DMG; publishes a release when a version tag is pushed
src/                          Python application source
  claude_copilot.py           Local gateway and Copilot request forwarding
  claude_copilot_desktop.py   Claude Desktop configuration sync and one-click setup
  claude_copilot_gui.py       Tk control panel
  claude_copilot_token.py     Local GitHub token storage
  assets/                     Interface images and colours
macos/                        Native macOS code and packaging
  launcher.m                  App launcher (embeds Python)
  copilot_transport.m         Network request helper
  manage_install.swift        Local installation helper
  ClaudeCopilot.icns          App icon
  make_icon.swift             Generates the app icon (swift macos/make_icon.swift)
  build_app.py                Builds the .app and the DMG
scripts/
  run-from-source.command     Runs the app from source
  install_local.sh            Replaces the installed app with a locally built DMG
tests/                        Unit tests and the interface smoke test
```

Intermediate build files go to `build/` and the DMG to `dist/`; neither is under version control.

## Run from source

Install Python 3 with Tkinter on macOS (for example the [Python.org macOS installer](https://www.python.org/downloads/release/python-31410/)), then run:

```sh
python3 -B src/claude_copilot_gui.py
```

You can also double-click `scripts/run-from-source.command`. When running from source, syncing and one-click setup for Claude Desktop need the native modules that ship with the packaged app; use the export option instead.

## Build the macOS app

Requires macOS and the Xcode Command Line Tools. From the repository root, run:

```sh
python3 -B macos/build_app.py
```

The script downloads the Python.org Python 3.14.10 installer and verifies its SHA-256, expands it, assembles and signs the app, and finally writes `dist/Claude-Copilot-<version>.dmg`. If you only changed `src/` or `macos/launcher.m`, you can quickly update an existing build:

```sh
python3 -B macos/build_app.py --refresh
```

To install it on this Mac (backs up and replaces `/Applications/Claude Copilot.app`; the arguments are the new version and the currently installed version):

```sh
scripts/install_local.sh 1.1.2 1.1.1
```

## Release

1. Update `APP_VERSION` (and increase `BUILD_VERSION`) in `macos/build_app.py`.
2. Merge or push the change to `main`.

Every push to `main` builds and tests the app, but only a push whose `APP_VERSION` has no matching tag yet publishes a release. GitHub Actions then creates the tag named exactly after the version (for example `1.1.0`) at the built commit and publishes the DMG with a SHA-256 checksum file. Other commits, pull requests, and a `BUILD_VERSION` change alone do not release. To re-run a release that failed before the tag was created, start the workflow manually on `main`. Without `MACOS_CERTIFICATE_BASE64`, the app is ad hoc signed and the release notes include the steps to allow the first launch.

For Developer ID signing and Apple notarization, add all of the following credentials under the repository's **Settings → Secrets and variables → Actions**. Once a certificate is configured, a signing or notarization failure stops the release.

- `MACOS_CERTIFICATE_BASE64` and `MACOS_CERTIFICATE_PASSWORD` hold the Base64 contents and export password of a **Developer ID Application** `.p12` that includes the private key.
- `APPLE_ID`, `APPLE_TEAM_ID`, and `APPLE_APP_SPECIFIC_PASSWORD` hold the Apple account used for notarization, the team ID matching the signing certificate, and that account's app-specific password.

## Tests

```sh
python3 -B -m unittest discover -s tests -p 'test_*.py'
PYTHONPATH=src python3 -B tests/gui_smoke.py
```

The gateway tests bind a loopback port with mock credentials. The interface smoke test needs Aqua Tk and a graphical session, so CI does not run it.
