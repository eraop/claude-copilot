# Claude Copilot

**English** | [简体中文](README.zh-CN.md)

A macOS control panel that runs a local gateway so Claude Code (in Claude Desktop or the terminal) uses your **GitHub Copilot** subscription.

> Independent project. Not supported by GitHub or Anthropic.

## Requirements

- macOS 11 or later, with access to `api.githubcopilot.com`
- A GitHub account with an active Copilot seat (personal or organization)
- [Claude Desktop](https://claude.ai/download) in `/Applications` or `~/Applications` (`brew install --cask claude`)

## Quick start

1. **Create a token.** Open [github.com/settings/personal-access-tokens/new](https://github.com/settings/personal-access-tokens/new), set *Resource owner* to your personal account, click **Add permissions** and add **Copilot Requests**. No repository access is needed. Copy the `github_pat_…` token.
2. **Install.** Download `Claude-Copilot-<version>.dmg` from [Releases](https://github.com/eraop/claude-copilot/releases), verify it, and drag **Claude Copilot** to Applications:
   ```bash
   shasum -a 256 -c Claude-Copilot-*.dmg.sha256
   ```
   If macOS blocks the first launch, go to **System Settings → Privacy & Security → Open Anyway**.
3. **Configure.** In Claude Copilot: paste the token → **Initialize** → pick a model and reasoning effort → **Start**.
4. **Connect Claude Desktop.** Click the gear (top right) → **Set Up Claude Desktop**, and allow the restart. Claude Desktop reopens in third-party inference mode with Claude Code.

Keep the gateway running while you use Claude Code. For in-app instructions, open **Settings → Claude Copilot Help**.

### Verify

```bash
cat ~/Library/Application\ Support/Claude-3p/configLibrary/_meta.json
```

It should list a `Claude Copilot Gateway` entry with `appliedId` pointing to it.

## Troubleshooting

If **Set Up Claude Desktop** fails, use **Settings → Export Claude Desktop Configuration**, import the JSON in Claude Desktop under **Developer → Configure Third-Party Inference**, then delete the file (it contains the local gateway key).

Common causes:

- Claude Desktop is not in `/Applications` or `~/Applications`.
- The token is not initialized yet, so the Claude Desktop items are hidden from the Settings menu.
- Running from source: one-click setup needs the packaged app's native modules; use Export.
- Claude Desktop is managed by MDM (`/Library/Managed Preferences/com.anthropic.claudefordesktop.plist`).
- `~/Library/Application Support/Claude-3p` is not owned by you or is writable by others.

If you previously chose Claude.ai sign-in in Claude Desktop, setup asks before switching to third-party inference. You can switch back in Claude Desktop at any time.

<details>
<summary>Prompt for an AI assistant to install everything</summary>

Paste this into an assistant that can run commands on your Mac (for example Claude Code). It pauses for steps only you can do.

```text
Install and configure Claude Copilot (https://github.com/eraop/claude-copilot) on this Mac so Claude Code in
Claude Desktop uses my GitHub Copilot subscription through the local gateway. Skip steps that are already done,
and wait for me to reply "done" after any step I must do in a browser or GUI. Never print, save or commit my token.

1. Check the macOS version, CPU architecture, and that https://api.githubcopilot.com is reachable.
2. Make sure Claude Desktop (bundle ID com.anthropic.claudefordesktop) is in /Applications or ~/Applications;
   otherwise run `brew install --cask claude` or have me download it from https://claude.ai/download.
3. Guide me to create a fine-grained PAT at https://github.com/settings/personal-access-tokens/new with only the
   "Copilot Requests" permission (added via "Add permissions"). Remind me the account needs an active Copilot seat.
4. Download the latest DMG with `gh release download --repo eraop/claude-copilot --pattern 'Claude-Copilot-*.dmg*'`
   (or have me download it from Releases), verify it with `shasum -a 256 -c`, and copy "Claude Copilot.app" to /Applications.
5. Have me paste the token → Initialize → choose model and effort → Start → Settings → Set Up Claude Desktop.
6. Verify that ~/Library/Application Support/Claude-3p/configLibrary/_meta.json applies "Claude Copilot Gateway",
   and that `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:52847/v1/models` returns 401.
7. If setup fails, have me use Settings → Export Claude Desktop Configuration and import it in Claude Desktop.
Summarize the result of each step at the end.
```

</details>

## Development

```
src/        Python app: gateway (claude_copilot.py), Claude Desktop setup, Tk UI, token storage
macos/      Native launcher, network helper, icon and DMG tooling, build_app.py
scripts/    run-from-source.command, install_local.sh
tests/      Unit tests and a GUI smoke test
```

**Run from source** (needs Python 3 with Tk 8.6+, e.g. the [python.org installer](https://www.python.org/downloads/macos/)):

```bash
python3 -B src/claude_copilot_gui.py
```

**Build** (needs Xcode Command Line Tools; writes `dist/Claude-Copilot-<version>.dmg`; add `--refresh` to update an existing build):

```bash
python3 -B macos/build_app.py
```

**Test:**

```bash
python3 -B -m unittest discover -s tests -p 'test_*.py'
```

```bash
PYTHONPATH=src python3 -B tests/gui_smoke.py
```

**Release:** bump `APP_VERSION` (and `BUILD_VERSION`) in `macos/build_app.py` and push to `main`. CI tags the version and publishes the DMG with a SHA-256 file. For Developer ID signing and notarization, add the `MACOS_CERTIFICATE_BASE64`, `MACOS_CERTIFICATE_PASSWORD`, `APPLE_ID`, `APPLE_TEAM_ID` and `APPLE_APP_SPECIFIC_PASSWORD` repository secrets; without them the app is ad hoc signed.
