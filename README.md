# Claude Copilot

## 给 AI 助手的自动安装提示词

把下面整段复制给能在这台 Mac 上执行命令的 AI 助手（例如 Claude Code、Codex），它会带你完成全部安装。需要你本人操作的步骤（登录 GitHub、创建 token、点击 macOS 安全提示、确认重启 Claude Desktop）它会停下来等你确认。

```text
请在这台 macOS 电脑上帮我完整安装并配置 Claude Copilot（https://github.com/eraop/claude-copilot），
让 Claude Desktop 里的 Claude Code 通过本地网关使用我的 GitHub Copilot 订阅。按顺序执行，每一步先检查是否已完成，已完成就跳过；
需要我在浏览器或图形界面里操作的步骤，请给出清晰指引并等我回复"好了"再继续。不要把我的 token 打印、写入文件或提交到任何仓库。

1. 环境检查：确认 macOS 版本、CPU 架构，以及能访问 https://api.githubcopilot.com（curl -sS -o /dev/null -w '%{http_code}' https://api.githubcopilot.com）。
2. 安装 Claude Desktop：检查 /Applications/Claude.app 或 ~/Applications/Claude.app 是否存在且 Bundle ID 为 com.anthropic.claudefordesktop
   （/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' /Applications/Claude.app/Contents/Info.plist）。
   不存在则用 `brew install --cask claude`，或让我从 https://claude.ai/download 下载并拖进"应用程序"。
3. （可选）安装 Claude Code 命令行：`command -v claude` 不存在时执行 `brew install --cask claude-code`
   或 `curl -fsSL https://claude.ai/install.sh | bash`，然后运行 `claude --version` 验证。
4. 引导我创建 GitHub fine-grained PAT：打开 https://github.com/settings/personal-access-tokens/new ，
   填写 Token name、Expiration，Resource owner 选我的个人账号；在 Permissions 区域点击 "Add permissions" 按钮，
   在弹出的列表中搜索并勾选 "Copilot Requests"（它属于账号权限，不需要选择任何仓库），确认它出现在已添加的权限列表中，
   其他权限保持默认，生成后复制以 github_pat_ 开头的 token。提醒我该账号必须有有效的 Copilot 订阅。token 只由我粘贴进 Claude Copilot 窗口。
5. 安装 Claude Copilot：如果已装 gh，执行 `gh release download --repo eraop/claude-copilot --pattern 'Claude-Copilot-*.dmg*' --dir ~/Downloads/claude-copilot`，
   用 `shasum -a 256 -c` 校验 .sha256 文件；否则让我从 Releases 页面下载。挂载 DMG，把 "Claude Copilot.app" 复制到 /Applications，卸载 DMG。
   首次打开若被 macOS 拦截，指引我到"系统设置 → 隐私与安全性"点"仍要打开"。
6. 让我在 Claude Copilot 中：粘贴 token → 点 Initialize → 选择模型和 reasoning effort → 点 Start →
   右上角 Settings 菜单 → Set Up Claude Desktop（提示重启时选是）。不需要先在 Claude Desktop 里手动选择第三方推理：
   Set Up 会自动创建 ~/Library/Application Support/Claude-3p 配置库，Claude Desktop 重启后即进入第三方推理模式。
   如果弹窗提示 Claude Desktop 已设置为 Claude.ai 登录，问我是否同意切换到第三方推理，我同意后再点"是"。
7. 验证：`cat ~/Library/Application\ Support/Claude-3p/configLibrary/_meta.json` 中有名为 "Claude Copilot Gateway" 的条目且 appliedId 指向它；
   `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:52847/v1/models` 返回 401（表示网关在运行，只是缺少密钥）；
   Claude Desktop 打开 Claude Code 后能正常对话。
8. 如果第 6 步的 Set Up Claude Desktop 失败，让我用 Settings → Export Claude Desktop Configuration 导出 JSON，在 Claude Desktop 的
   Developer → Configure Third-Party Inference 中导入，然后删除导出的文件。
最后汇总每一步的结果和任何未完成的事项。
```

Claude Copilot is a macOS control panel that forwards Claude Code model requests to GitHub Copilot through a local gateway. It is an independent project; neither GitHub nor Anthropic supports this integration.

## 新电脑完整安装步骤

### 1. 准备条件

- macOS 电脑，能访问 `api.githubcopilot.com`。
- 一个开通了 GitHub Copilot（个人或组织席位均可）的 GitHub 账号。

### 2. 安装 Claude Desktop（内含 Claude Code）

从 <https://claude.ai/download> 下载 Claude Desktop，拖到"应用程序"。Claude Copilot 只在 `/Applications/Claude.app` 或 `~/Applications/Claude.app` 查找它。也可以用 Homebrew：

```bash
brew install --cask claude
```

如果还想在终端里使用 Claude Code 命令行（可选）：

```bash
brew install --cask claude-code
```

安装后用 `claude --version` 确认。

### 3. 创建 GitHub token

1. 登录 GitHub 后打开 <https://github.com/settings/personal-access-tokens/new>（也可以从 Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token 进入）。
2. 填写 **Token name**，选择 **Expiration**（过期时间），**Resource owner** 选你的个人账号。**Repository access** 保持默认即可，不需要授权任何仓库。
3. 在 **Permissions** 区域点击 **Add permissions** 按钮，在弹出的列表中搜索并勾选 **Copilot Requests**。它是账号权限，默认不会出现在页面上，必须通过 **Add permissions** 手动添加。添加后确认它出现在已添加的权限列表里；其他权限都不需要。
4. 生成并复制以 `github_pat_` 开头的 token。它只需粘贴到 Claude Copilot 窗口，不要保存到仓库或聊天记录中。

### 4. 安装 Claude Copilot

从 Releases 下载 `Claude-Copilot-<version>.dmg` 和对应的 `.sha256`，校验后安装：

```bash
cd ~/Downloads && shasum -a 256 -c Claude-Copilot-*.dmg.sha256
```

打开 DMG，把 **Claude Copilot** 拖到"应用程序"。如果 macOS 拦截首次启动，到 **系统设置 → 隐私与安全性** 点 **仍要打开**。

### 5. 在 Claude Copilot 中完成配置

1. 粘贴 token，点 **Initialize**，等待模型列表加载。
2. 选择模型和 reasoning effort，点 **Start** 启动网关。
3. 打开 **Settings** 菜单，选 **Set Up Claude Desktop**，提示重启 Claude Desktop 时选择是。Claude Desktop 会重启，进入第三方推理模式并打开 Claude Code。

不需要先在 Claude Desktop 里手动选择第三方推理。如果你曾在 Claude Desktop 中选择用 Claude.ai 登录，Set Up 会先询问是否切换到第三方推理；同意后才会修改。之后可以在 Claude Desktop 中切回 Claude.ai 登录。

使用期间保持 Claude Copilot 网关运行。

### 6. 验证

```bash
cat ~/Library/Application\ Support/Claude-3p/configLibrary/_meta.json
```

其中应有名为 `Claude Copilot Gateway` 的条目，且 `appliedId` 指向它。在 Claude Desktop 的 Claude Code 中发一条消息，能正常回复即成功。

### 常见问题：Set Up Claude Desktop 是怎么切换到第三方推理的？

Claude Desktop 无论处于哪种模式，都把第三方推理的数据放在 `~/Library/Application Support/Claude-3p/`。启动时它会读取其中 `configLibrary/_meta.json` 的 `appliedId` 指向的配置；只要这份配置设置了 `inferenceProvider`，且 `Claude-3p/claude_desktop_config.json` 中没有记录 `"deploymentMode": "1p"`（用户选择了 Claude.ai 登录），它就会以第三方推理模式启动。

旧版本的 Set Up 要求 `claude_desktop_config.json` 已存在且 `deploymentMode` 为 `3p`，而新电脑上从未选择过第三方推理，这个文件不存在，所以会报 "Claude Desktop is not using third-party inference yet"。现在 Set Up 会在需要时以仅当前用户可访问的权限（0700）创建 `Claude-3p` 和 `configLibrary`，写入并应用网关配置；只有在记录为 `1p` 时，才会在你确认后把它改为 `3p`。这一行为基于 Claude Desktop 当前版本的实现，若以后版本变化导致失败，请使用下面的导出方式。

可能导致失败的情况：

- **Claude Desktop 不在 `/Applications` 或 `~/Applications`**：提示 "Claude Desktop was not found"。
- **还没点 Initialize**：Settings 菜单里不会出现 Claude Desktop 相关选项。
- **从源码运行**：缺少打包应用里的原生模块，只能用 Export，需安装打包好的应用才能一键设置。
- **Claude Desktop 由组织 MDM 管理**（存在 `/Library/Managed Preferences/com.anthropic.claudefordesktop.plist`）：无法写入本地配置，请联系管理员。
- **配置目录权限不对**（不属于当前用户或对组/其他人可写）：用 `ls -ld ~/Library/Application\ Support/Claude-3p` 检查并修正。

如果仍无法自动设置，使用 **Settings → Export Claude Desktop Configuration** 导出 JSON，在 Claude Desktop 的 **Developer → Configure Third-Party Inference** 中导入。导出的 JSON 含本地网关密钥，导入后请删除。

## Download and install

- **Releases**: download `Claude-Copilot-<version>.dmg` (with its `.sha256` checksum file) from the repository's Releases page.
- **Latest build**: open the most recent successful **Build macOS app** run on the Actions page and download the `Claude-Copilot-macOS` artifact.

Open the DMG, drag **Claude Copilot** to Applications, and launch it from Applications. Releases with an ad hoc signed app include first-launch steps in their release notes.

Releases built without a Developer ID certificate and Actions development builds are ad hoc signed. If you have confirmed that the download comes from a trusted source and has not been tampered with, open **System Settings → Privacy & Security** after macOS blocks the first launch and click **Open Anyway**.

## Usage

Enter a GitHub fine-grained PAT with the **Copilot Requests** permission, click **Initialize** to verify the credential and load the models, choose a model and reasoning effort, then click **Start**.

The first time you use it with Claude Desktop, initialize your token and choose **Set Up Claude Desktop** in **Settings**; the gateway does not need to be running. The app writes the gateway configuration to Claude Desktop's third-party inference configuration library, makes it the active configuration, and restarts Claude Desktop (into Claude Code if the gateway is running). On a Mac where Claude Desktop has never used third-party inference, setup creates the configuration library, and Claude Desktop starts in third-party mode. If Claude Desktop records that you chose Claude.ai sign-in, setup asks before switching it. If setup still fails, use **Export Claude Desktop Configuration** to export the JSON and import it manually under **Developer → Configure Third-Party Inference**. The exported JSON contains the local gateway key, so keep it outside the repository. Keep the gateway running while you use it.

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
scripts/install_local.sh 1.1.5 1.1.4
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
