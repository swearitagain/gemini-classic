# Gemini 皮肤 1.0.0

[下载 Windows 完整版](https://github.com/swearitagain/gemini-classic/releases/download/v1.0.0/Gemini-Full-v1.0.0.exe)  ·  [发布记录](https://github.com/swearitagain/gemini-classic/releases/tag/v1.0.0)  ·  [SHA-256](docs/Full-SHA256.txt)

适用于《艾尔登法环 黑夜君临》基米整合包 2.8.2 beta8 和 beta9 的非官方自制皮肤。**下载一个 EXE 即可**，里面有皮肤、可选角色语音和离线管理器。无需另装 Python 或下载源码。

Gemini 保留了原来的异色瞳、发型和脸型。站立和冲刺时尾巴有不同的摆幅，衣柜可独立开关星饰。战技会说「极其精准！」，还可以试试唤声泥颅「你长得很好看」。共 18 类、56 句 AI 合成短音。

<img src="docs/full.png" alt="Gemini 1.0.0 完整版安装窗口，目录仅作示例" width="506">

## 怎么安装

1. 退出游戏和基米启动器，包括托盘里的启动器。双击安装器。
2. 确认基米目录。没有自动找到时，选包含 `Launcher` 的文件夹，或把启动器拖进窗口。单独编译的纯安装器还需选择或拖入 `.gmpack`。
3. 按需勾选「同时安装角色语音」。点击「一键安装」，核对目录和槽位后确认。
4. 进游戏按 F5，在衣柜的「自制」里选择「Gemini皮肤」。语音在「体态与声音」中另选。可从衣柜开关「星饰光晕」。

## 更新、修复和卸载

- 新版本离线包可直接拖入窗口。管理器优先复用本套原槽位。没有空位、出现同名冲突或遇到无效签名时会提示处理。
- 检出部件损坏或姿态丢失时，主按钮会变为「一键修复」。如果还有其他已装皮肤缺少姿态登记，确认后也会补登。可先点「检测详情」查看清单。
- 「更多」提供切换离线包、撤销上次变更和卸载。卸载前先在游戏里换回其他外观和原声，再退出游戏及启动器。最近一次备份按目标目录分别保存在 `%LOCALAPPDATA%\Gemini皮肤管理器\targets` 下。
- 安装器离线工作。单独运行不会启动游戏。可选参数 `--launch-guard` 会在检查通过、已安装且无需修复或更新时打开基米启动器。

## 源码与构建

[窗口与操作逻辑](ui/Installer.cs) · [安装和回滚](src/manager.py) · [签名核验](src/Bridge.cs.in) · [导入桥接](src/Import.cs) · [构建及测试步骤](docs/build.md)

本仓库源码和纯安装器不含 Gemini 角色模型、贴图、角色配音、基米整合包文件或签名私钥。程序内置 Python 运行库，相关许可见「更多 → 关于与许可」。完整包的模型、姿态、头像和录音与 ROG Ally 上通过单人实测的 0.3.8 成品逐字节一致。已在隔离副本中验证 1.0.0 全新安装及 0.3.8 原槽升级。

## 已知情况

- 星饰开关已验证。部分环境中，衣柜亮度和光晕滑条会保存数值，画面却没有变化。
- 守护者战技快速转身时，左侧发梢与盾缘可能短暂重叠。尚未验证联机同步和深渊模式。

## 署名与使用范围

本作品仅供非商业使用。角色设计 **ZipZipPipe**，3D 模型来自 **dora2114 / AI Girls 3D** 的 [Gemini Classic（Tripo）](https://github.com/dora2114/ai-girls-3d/blob/main/models/gemini-classic/README.md)。[上游说明](https://github.com/dora2114/ai-girls-3d/blob/main/NOTICE.md) 未确认具体模型文件的再分发许可。角色语音使用 [HachiMic 的哈基米预设](https://github.com/Hajimi0721owo/HachiMic/blob/main/presets/LICENSE.md) 在本地合成，完整录音许可随程序附带。游戏、基米整合包与衣柜插件需要自行准备。
