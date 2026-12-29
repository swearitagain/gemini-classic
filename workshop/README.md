# Gemini 1.0.4 工坊目录版

完整安装包在 GitHub 上名为 `Gemini-Skin-Full-v1.0.4.zip`，在夸克网盘上名为 `Gemini皮肤_安装管理器_v1.0.4.zip`。解压后打开 `Gemini皮肤管理器.exe`。详细步骤见[使用说明](使用说明.md)。

## 对照源码

| 包内文件 | 对应源码或来源 |
| --- | --- |
| Gemini皮肤管理器.exe | [入口](../ui/Program.cs)、[窗口](../ui/Installer.cs)、[进程调用](../ui/Core.cs)、[目录版文件读取与校验](Resources.cs) |
| manager.py | [安装与回滚](../src/manager.py)，构建时将开发模式标记设为 False |
| Bridge.exe | [桥接与签名验证](../src/Bridge.cs.in) |
| Import8.dll、Import9.dll、Import11.dll | [导入组件](../src/Import.cs)，分别引用 1.3.3、1.3.4、1.3.5 编译，1.3.6 和 1.3.7 共用 Import11.dll |
| runtime | Python 嵌入版。随包文件见 [build.py](../build.py) 中的 RUNTIME，许可见包内的 runtime/LICENSE.txt |

使用 [构建说明](../docs/build.md) 中的 `--workshop` 命令生成目录版。管理器直接读取解压目录中的文件，启动时核对程序组件的摘要，安装前验证皮肤包签名。主程序不嵌入程序压缩包或模型。原 `v1.0.2` 标签保留了单文件版的发布记录。

## 核对工坊下载包

[文件清单](contents-v1.0.4.json) 记录了此次提交的 ZIP、24 个程序与脚本（含 manager.py、13 个 EXE 和 DLL、10 个 Python 扩展模块）、签名皮肤包的 SHA-256。程序相对路径从解压出的 `Gemini皮肤` 文件夹开始。校验的是实际送审文件，重新编译的二进制摘要可能不同。

在下载目录运行以下命令可核对压缩包。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath '.\Gemini皮肤_安装管理器_v1.0.4.zip'
```
