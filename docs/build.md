# 构建与检查

## 构建安装器

在 Windows x64 使用 Python 3.11 以上版本和 .NET Framework 4.8 的 C# 编译器。准备独立工作目录。请勿直接以正在游玩的游戏目录作为测试目标。

- `.local/runtime` 放 Python 3.14.3 x64 嵌入版，保留官方运行库和 LICENSE.txt。实际装入程序的文件由 [build.py](../build.py) 中的 RUNTIME 指定。
- `.local/references/beta8/Launcher/App` 和 `.local/references/beta9/Launcher/App` 分别放对应启动器的完整本地参考副本。构建时核对 [版本摘要](../src/versions.json)，只用作编译引用。
- [publisher.xml](../src/publisher.xml) 只含配套公钥。构建完整版本时需自备发布者签名且版本匹配的离线包及语音许可。

在仓库根目录运行以下 PowerShell 命令。

```powershell
python -B -X utf8 build.py --runtime .local/runtime --references .local/references
python -B -X utf8 build.py --runtime .local/runtime --references .local/references --pack .local/Gemini.gmpack --notice .local/voice-license.md
python -B -X utf8 build.py --workshop --runtime .local/runtime --references .local/references --pack .local/Gemini.gmpack --notice .local/voice-license.md
```

三条命令独立，产物都在 `dist`。前两条分别生成纯程序和带皮肤的单文件安装器，启动时在临时目录展开程序组件。第三条生成工坊 ZIP。各版本在安装时都会验证皮肤包签名和载荷摘要。

### 工坊目录版

将 ZIP 解压到空目录，运行 `Gemini皮肤/Gemini皮肤管理器.exe`。管理器使用自身所在的目录，核对程序文件摘要，再调用同目录下的脚本和 Python 运行库。界面资源来自独立的 PNG。退出时保留整个解压目录。相关代码在 [workshop/Resources.cs](../workshop/Resources.cs)。

提交工坊时，请从该 ZIP 解压出的文件夹中选择全部 EXE 和 DLL，包括 runtime 子目录。当前共 12 个。使用同一份 ZIP 提供下载和审核附件，避免分别编译产生差异。

## 验证

[Inspect.cs](../tests/Inspect.cs) 读取成品资源，在隐藏窗口上模拟界面状态，检查按钮和三档缩放。按顺序传入 EXE、全新检查输出目录和可选的测试 App 目录。只读检测结果与真实安装流程分别验证。

```powershell
$csc = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $csc /nologo /platform:x64 /codepage:65001 /r:System.Drawing.dll /r:System.Windows.Forms.dll /r:System.Web.Extensions.dll /out:dist\Inspect.exe tests\Inspect.cs
& .\dist\Inspect.exe .\dist\Gemini-Installer-v1.0.2.exe .local\public-inspection
& .\dist\Inspect.exe .\dist\Gemini-Full-v1.0.2.exe .local\full-inspection
Expand-Archive -LiteralPath '.\dist\Gemini皮肤_安装管理器_v1.0.2.zip' -DestinationPath .local\workshop
& .\dist\Inspect.exe '.\.local\workshop\Gemini皮肤\Gemini皮肤管理器.exe' .local\workshop-inspection
```

检验工坊版时，下面命令的 `--decoded` 直接指向 `.local/workshop/Gemini皮肤`。

[roundtrip.py](../tests/roundtrip.py) 需要仅用于测试的独立夹具。根目录含 `Game` 和 `beta8`、`beta9` 两个参考副本。Game 内需有零字节 nightreign.exe 和自备的本地压缩组件。每个副本的 Launcher/App 下放零字节 NightreignModLauncher.exe、.gemini-test 标记、对应程序集与原生组件，并使用独立的测试姿态配置。保留基础 profiles 表项，不带真实玩家资料。

```powershell
python -B -X utf8 tests/roundtrip.py --decoded .local/full-inspection/decoded --fixture .local/fixtures --beta 8 --report .local/result8.json
python -B -X utf8 tests/roundtrip.py --decoded .local/full-inspection/decoded --fixture .local/fixtures --beta 9 --prior .local/prior.gmpack --report .local/result9.json
```

测试会复制夹具到一次性目录，再分别模拟进程占用和空闲，调用真实导入组件。覆盖第 1 格全新安装、第 10 格原地升级、语音补装、冲突、满槽、签名拒绝、姿态修复、部件修复、卸载与撤销。测试脚本不打入安装器。

## 回滚和覆盖安装

[写入与撤销测试](../tests/transaction.py) 只操作自动创建的临时目录。它会模拟写入冲突、文件占用和用户在检查后修改了文件的情况。覆盖安装测试使用两个版本号相同、签名有效且模型或姿态不同的本地构建。把较早构建的包传给 `--prior`。

```powershell
python -B -X utf8 tests/transaction.py .local/full-inspection/decoded .local/transaction.json
python -B -X utf8 tests/roundtrip.py --decoded .local/full-inspection/decoded --fixture .local/fixtures --beta 9 --prior .local/earlier-build.gmpack --same-version --report .local/refresh.json
```

安装后单独替换语音或头像，会触发冲突保护。已登记的语音流如果被截断且仍保留和本包一致的完整文件头，允许修复。测试还会检查未收录的启动器、未知整合包版本、穿戴中的皮肤和使用中的语音，确认不会误写或误删。

## 1.0.2 验证

本次更新只替换一条语音。检查了两个安装器的内嵌资源与版本、完整包签名和语音帧格式，另有 [1.0.1 原槽升级与实际播放记录](voice-1.0.2.md)。以下保留 1.0.1 的全套安装器回归结果。

## 1.0.1 验证

[beta8 全新安装](test-beta8.json) · [beta8 升级](test-upgrade8.json) · [beta9 升级](test-beta9.json) · [事务检查](test-transaction.json)

```powershell
python -B -X utf8 tests/height.py
python -B -X utf8 tests/lighting.py
```

两个测试均使用临时目录和模拟数据，不修改系统显卡偏好。1.0.1 的离线包在签名清单中声明可选身高为 99%。安装与更新不写入身高。只有已安装的同一套皮肤且当前实际选用时才会显示操作。确认后再次核对清单、槽位与衣柜文件摘要。旧版本的[同版刷新记录](test-refresh.json)保留用于回归对照。
