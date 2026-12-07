# Claude Copilot

Claude Copilot 是一个 macOS 控制面板，通过本机网关把 Claude Code 的模型请求转发给 GitHub Copilot。它是独立项目，GitHub 和 Anthropic 不提供对此集成的支持。

## 从源码运行

在 macOS 安装带 Tkinter 的 Python 3。可使用 [Python.org 的 macOS 安装包](https://www.python.org/downloads/release/python-31410/)。

```sh
python3 -B outputs/claude_copilot_gui.py
```

也可双击 `outputs/打开 Claude Copilot.command`。输入具有 **Copilot Requests** 权限的 GitHub fine-grained PAT，点击 **Initialize** 验证凭据并加载模型，选择模型和推理强度，再点击 **Start**。

首次在 Claude Desktop 使用时，启动网关，在 Claude Copilot 的 **Settings** 中导出配置，再到 Claude Desktop 的 **Developer → Configure Third-Party Inference** 导入并应用。打包版在同步发现缺少可用的本地网关配置时，也会在错误提示后提供 **Export Configuration…**。保持网关运行，然后点击 **Reopen Claude Code**。导出的 JSON 含本机网关密钥，请保存在仓库之外。

## 构建 macOS 应用

需要 macOS、Python 3 和 Xcode Command Line Tools。从 Python.org 下载上面链接的 Python 3.14.10 macOS 安装包，放到 `work/macos/python-3.14.10.pkg`。从仓库根目录执行以下命令。构建使用安装包解包后的文件。

```sh
printf '%s\n' '286c7018aa2730f6747ca433dccdc2b31be45f078a9ea0ffa44d5f06368fd2d7  work/macos/python-3.14.10.pkg' |
  shasum -a 256 -c - &&
  pkgutil --expand-full work/macos/python-3.14.10.pkg work/macos/python-expanded &&
  test -d work/macos/python-expanded/Python_Framework.pkg/Payload/Versions/3.14 &&
  test -f 'work/macos/python-expanded/Python_Applications.pkg/Payload/Python 3.14/License.rtf' &&
  python3 -B work/macos/build_app.py
```

生成的应用位于 `work/macos/stage/Claude Copilot.app`，采用本地临时签名（ad hoc）。首次运行完整命令时，`python-expanded` 和 `stage` 目录须尚未创建。

## 测试

```sh
python3 -B -m unittest discover -s work -p 'test_claude_copilot_desktop*.py'
PYTHONPATH=outputs python3 -B work/macos/smoke_compact_gui.py
```

网关测试以模拟凭据绑定本机回环端口。界面测试需要 macOS 的 Aqua Tk 和可用的图形会话。
