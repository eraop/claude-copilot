# Claude Copilot

Claude Copilot 是一个 macOS 控制面板，通过本机网关把 Claude Code 的模型请求转发给 GitHub Copilot。它是独立项目，GitHub 和 Anthropic 不提供对此集成的支持。

## 下载安装

- **正式版本**：在仓库的 Releases 页面下载 `Claude-Copilot-<版本>.dmg`（附带 `.sha256` 校验文件）。
- **最新构建**：在 Actions 页面打开最近一次成功的 **Build macOS app** 运行，从 Artifacts 下载 `Claude-Copilot-macOS`。

打开 DMG，把 **Claude Copilot** 拖到“应用程序”，然后从“应用程序”启动。使用 ad hoc 签名的 Release 会在发布说明中附上首次启动步骤。

`v1.0.16` 和 Actions 开发构建也使用临时签名（ad hoc）。如果你确认下载来源可信且文件未被篡改，在首次打开被拦截后，可到 **系统设置 → 隐私与安全性** 点击 **仍要打开**。

## 使用

输入具有 **Copilot Requests** 权限的 GitHub fine-grained PAT，点击 **Initialize** 验证凭据并加载模型，选择模型和推理强度，再点击 **Start**。

首次配合 Claude Desktop 使用时，启动网关后在 **Settings** 中选择 **Set Up Claude Desktop**：应用会把网关配置写入 Claude Desktop 的第三方推理配置库并设为当前配置，然后重启 Claude Desktop 进入 Claude Code。若 Claude Desktop 尚未切换到第三方推理模式，请先在 Claude Desktop 中选择一次第三方推理，或用 **Export Claude Desktop Configuration…** 导出 JSON，在 **Developer → Configure Third-Party Inference** 中手动导入。导出的 JSON 含本机网关密钥，请保存在仓库之外。使用期间保持网关运行。

## 项目结构

```
.github/workflows/build.yml   CI：运行测试、构建 DMG；推送 v* 标签时发布 Release
src/                          Python 应用源码
  claude_copilot.py           本机网关与 Copilot 请求转发
  claude_copilot_desktop.py   Claude Desktop 配置同步与一键设置
  claude_copilot_gui.py       Tk 控制面板
  claude_copilot_token.py     GitHub token 本地存储
  assets/                     界面图片与配色
macos/                        macOS 原生代码与打包
  launcher.m                  应用启动器（内嵌 Python）
  copilot_transport.m         网络请求辅助程序
  manage_install.swift        本地安装辅助程序
  ClaudeCopilot.icns          应用图标
  make_icon.swift             生成应用图标（swift macos/make_icon.swift）
  build_app.py                构建 .app 与 DMG
scripts/
  run-from-source.command     从源码运行
  install_local.sh            用本地构建的 DMG 替换已安装版本
tests/                        单元测试与界面冒烟测试
```

构建产生的中间文件位于 `build/`，DMG 位于 `dist/`，两者都不纳入版本控制。

## 从源码运行

在 macOS 安装带 Tkinter 的 Python 3（可使用 [Python.org 的 macOS 安装包](https://www.python.org/downloads/release/python-31410/)），然后执行：

```sh
python3 -B src/claude_copilot_gui.py
```

也可双击 `scripts/run-from-source.command`。从源码运行时，同步和一键设置 Claude Desktop 需要打包版提供的原生模块，可改用导出功能。

## 构建 macOS 应用

需要 macOS 和 Xcode Command Line Tools。在仓库根目录执行：

```sh
python3 -B macos/build_app.py
```

脚本会下载 Python.org 的 Python 3.14.10 安装包并校验 SHA-256，解包后组装、签名应用，最后生成 `dist/Claude-Copilot-<版本>.dmg`。只修改了 `src/` 或 `macos/launcher.m` 时，可在已有构建上快速更新：

```sh
python3 -B macos/build_app.py --refresh
```

安装到本机（会备份并替换 `/Applications/Claude Copilot.app`，参数为新版本号和当前已安装版本号）：

```sh
scripts/install_local.sh 1.0.16 1.0.15
```

## 发布

1. 修改 `macos/build_app.py` 中的 `APP_VERSION` 与 `BUILD_VERSION` 并提交。
2. 推送与版本一致的新标签，例如 `git tag v1.0.17 && git push origin v1.0.17`。

GitHub Actions 会校验标签与 `APP_VERSION` 一致，并随 DMG 发布 SHA-256 校验文件。未配置 `MACOS_CERTIFICATE_BASE64` 时，App 使用 ad hoc 签名，Release 说明会包含首次启动的放行步骤。

如需 Developer ID 签名和 Apple 公证，请在仓库的 **Settings → Secrets and variables → Actions** 配齐以下凭据。配置证书后，签名或公证失败会中止发布。

- `MACOS_CERTIFICATE_BASE64` 和 `MACOS_CERTIFICATE_PASSWORD` 分别保存含私钥的 **Developer ID Application** `.p12` 的 Base64 内容和导出密码。
- `APPLE_ID`、`APPLE_TEAM_ID` 和 `APPLE_APP_SPECIFIC_PASSWORD` 分别保存用于公证的 Apple 账户、与签名证书一致的团队 ID，以及该账户的 App 专用密码。

## 测试

```sh
python3 -B -m unittest discover -s tests -p 'test_*.py'
PYTHONPATH=src python3 -B tests/gui_smoke.py
```

网关测试以模拟凭据绑定本机回环端口。界面冒烟测试需要 Aqua Tk 和可用的图形会话，CI 中不运行。
