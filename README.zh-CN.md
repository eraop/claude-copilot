# Claude Copilot

[English](README.md) | **简体中文**

一个 macOS 控制面板：在本地运行网关，让 Claude Code（Claude Desktop 内或终端）使用你的 **GitHub Copilot** 订阅。

> 独立项目，GitHub 和 Anthropic 均不提供支持。

## 准备条件

- macOS 11 或更高版本，能访问 `api.githubcopilot.com`
- 开通了 Copilot（个人或组织席位）的 GitHub 账号
- [Claude Desktop](https://claude.ai/download)，安装在 `/Applications` 或 `~/Applications`（也可 `brew install --cask claude`）

## 快速开始

1. **创建 token**：打开 [github.com/settings/personal-access-tokens/new](https://github.com/settings/personal-access-tokens/new)，*Resource owner* 选个人账号，点 **Add permissions** 添加 **Copilot Requests**，无需授权任何仓库。复制 `github_pat_…` 开头的 token。
2. **安装**：从 [Releases](https://github.com/eraop/claude-copilot/releases) 下载 `Claude-Copilot-<version>.dmg`，校验后把 **Claude Copilot** 拖到"应用程序"：
   ```bash
   shasum -a 256 -c Claude-Copilot-*.dmg.sha256
   ```
   若首次打开被 macOS 拦截，到 **系统设置 → 隐私与安全性** 点 **仍要打开**。
3. **配置**：在 Claude Copilot 中粘贴 token → **Initialize** → 选择模型和 reasoning effort → **Start**。
4. **连接 Claude Desktop**：点右上角齿轮 → **Set Up Claude Desktop**，同意重启。Claude Desktop 会以第三方推理模式重新打开 Claude Code。

使用期间保持网关运行。应用内说明见 **Settings → Claude Copilot Help**。

### 验证

```bash
cat ~/Library/Application\ Support/Claude-3p/configLibrary/_meta.json
```

其中应有 `Claude Copilot Gateway` 条目，且 `appliedId` 指向它。

## 常见问题

如果 **Set Up Claude Desktop** 失败，使用 **Settings → Export Claude Desktop Configuration** 导出 JSON，在 Claude Desktop 的 **Developer → Configure Third-Party Inference** 中导入，然后删除该文件（其中含本地网关密钥）。

常见原因：

- Claude Desktop 不在 `/Applications` 或 `~/Applications`。
- 还没 Initialize token，Settings 菜单里不会显示 Claude Desktop 相关选项。
- 从源码运行：一键设置依赖打包应用里的原生模块，请改用 Export。
- Claude Desktop 由组织 MDM 管理（存在 `/Library/Managed Preferences/com.anthropic.claudefordesktop.plist`）。
- `~/Library/Application Support/Claude-3p` 不属于当前用户，或对其他用户可写。

如果你之前在 Claude Desktop 中选择了 Claude.ai 登录，Set Up 会先询问是否切换到第三方推理；之后可随时在 Claude Desktop 中切回。

<details>
<summary>让 AI 助手自动安装的提示词</summary>

把下面内容粘贴给能在你的 Mac 上执行命令的 AI 助手（例如 Claude Code），需要你本人操作的步骤它会停下来等你。

```text
请在这台 Mac 上安装并配置 Claude Copilot（https://github.com/eraop/claude-copilot），让 Claude Desktop 里的
Claude Code 通过本地网关使用我的 GitHub Copilot 订阅。已完成的步骤直接跳过；需要我在浏览器或图形界面操作的步骤，
等我回复"好了"再继续。不要打印、保存或提交我的 token。

1. 检查 macOS 版本、CPU 架构，以及能否访问 https://api.githubcopilot.com。
2. 确认 Claude Desktop（Bundle ID 为 com.anthropic.claudefordesktop）在 /Applications 或 ~/Applications；
   否则执行 `brew install --cask claude`，或让我从 https://claude.ai/download 下载。
3. 引导我在 https://github.com/settings/personal-access-tokens/new 创建 fine-grained PAT，只通过 "Add permissions"
   添加 "Copilot Requests" 权限，并提醒我该账号必须有有效的 Copilot 订阅。
4. 用 `gh release download --repo eraop/claude-copilot --pattern 'Claude-Copilot-*.dmg*'` 下载最新 DMG
   （或让我从 Releases 下载），用 `shasum -a 256 -c` 校验，把 "Claude Copilot.app" 复制到 /Applications。
5. 让我粘贴 token → Initialize → 选择模型和 effort → Start → Settings → Set Up Claude Desktop。
6. 验证 ~/Library/Application Support/Claude-3p/configLibrary/_meta.json 应用了 "Claude Copilot Gateway"，
   且 `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:52847/v1/models` 返回 401。
7. 如果设置失败，让我用 Settings → Export Claude Desktop Configuration 导出并在 Claude Desktop 中导入。
最后汇总每一步的结果。
```

</details>

## 开发

```
src/        Python 应用：网关（claude_copilot.py）、Claude Desktop 设置、Tk 界面、token 存储
macos/      原生启动器、网络辅助程序、图标与 DMG 工具、build_app.py
scripts/    run-from-source.command、install_local.sh
tests/      单元测试和界面冒烟测试
```

**从源码运行**（需要带 Tk 8.6+ 的 Python 3，例如 [python.org 安装包](https://www.python.org/downloads/macos/)）：

```bash
python3 -B src/claude_copilot_gui.py
```

**构建**（需要 Xcode Command Line Tools，产物为 `dist/Claude-Copilot-<version>.dmg`；加 `--refresh` 可快速更新已有构建）：

```bash
python3 -B macos/build_app.py
```

**测试：**

```bash
python3 -B -m unittest discover -s tests -p 'test_*.py'
```

```bash
PYTHONPATH=src python3 -B tests/gui_smoke.py
```

**发布**：修改 `macos/build_app.py` 中的 `APP_VERSION`（并增加 `BUILD_VERSION`），推送到 `main`。CI 会打版本 tag 并发布 DMG 及 SHA-256 文件。如需 Developer ID 签名和公证，在仓库 Secrets 中配置 `MACOS_CERTIFICATE_BASE64`、`MACOS_CERTIFICATE_PASSWORD`、`APPLE_ID`、`APPLE_TEAM_ID`、`APPLE_APP_SPECIFIC_PASSWORD`；未配置时使用 ad hoc 签名。
