# Noesis 与真实导出

仓库自带锁定的 Noesis 4.474，插件源码就在它的插件目录里，不需要部署。`tools/` 用同一份 Noesis 执行导出并留下验收记录。

## 目录与发布边界

```text
runtime/noesis/                           Git：锁定的 255 个 Noesis 发行文件
runtime/noesis/plugins/python/            Git：其中 fmt_nd_pak.py、inc_nd_*.py、NDPartPresets.json、
                                          NDConfig.example.json 是本项目的插件源码
  NDConfig.json                           本地忽略：本机资源目录
  NDTextureHashes.json                    本地忽略：贴图索引
  NDRawDataStarts.json                    本地忽略：贴图数据起点
  __pycache__/                            本地忽略：字节码
runtime.lock.json                         Git：版本、发行指纹和关键文件哈希
tools/check_runtime.py                    Git：核对 Noesis 文件，不修改任何内容
tools/export_animation.py                 Git：真实导出入口
artifacts/noesis/<运行编号>/              本地忽略：FBX、日志和运行记录
```

## 首次使用

1. 把 `NDConfig.example.json` 复制为同目录的 `NDConfig.json`，填写本机资源根；**已有配置不要覆盖**。建议使用绝对路径，相对路径以该文件所在目录为基准。
2. 启动 `runtime/noesis/Noesis64.exe`，或使用下面的导出工具。

`ND_TLOUP1_ROOT` 等进程环境变量会覆盖 JSON，详见 [使用说明](usage.md)。本机配置不进入 Git，也不写入 `runtime.lock.json`。

## 修改插件

直接编辑 `runtime/noesis/plugins/python/` 里的源码，重启 Noesis 后生效。已经打开的 Noesis 仍使用旧插件和旧索引，不会自动重新载入。

新增模块时，把文件名加入 `tools/noesis_runtime.py` 的 `PLUGIN_FILES`，否则核对时会被当作多余的 Noesis 文件。

## 核对 Noesis 文件

```powershell
python -B tools/check_runtime.py
```

它把发行文件与 `runtime.lock.json` 比较，并确认插件文件齐全。Noesis 自己的文件只能整体换成另一个锁定版本，不能单独修改；误改的文件可以从 `git status` 看到，用 `git restore <文件>` 恢复。

`.gitattributes` 对 Noesis 的文件关闭了换行符转换，否则作者的 `ReadMe.txt` 会被改动，指纹也对不上。

## 锁定的具体范围

`runtime.lock.json` 固定 255 个发行文件，共 110798302 字节，并单列以下关键组件的哈希：

- `Noesis64.exe` 与原始 `ReadMe.txt`。
- x64 主库、OpenGL 库、Python 插件、FBX 插件和通用扩展插件。
- `core321.zip`、`inc_noesis.py`、`noewin.py`。

整体指纹由按路径排序的 `[相对路径, 字节数, 文件SHA256]` 列表生成：使用 ASCII JSON、无额外空白，再对其字节计算 SHA-256。规则标识为 `noesis-distribution-v1`。

本项目的插件、个人 ND 配置、两个 ND 生成缓存、`__pycache__` 和 `.pyc/.pyo` 不属于发行指纹。发行目录中额外加入的其他插件会造成指纹不匹配。

这是本项目现有本地基线的指纹，不声称任意来源的同名 4.474 压缩包都相同。升级宿主需要单独审核、建立新锁并重跑验证；工具不会自动“学习”未知二进制。

该锁也不是完整的操作系统、系统 DLL、GPU 驱动或游戏资产环境锁。

## 首次加载高清贴图

仓库不含 `NDTextureHashes.json`、`NDRawDataStarts.json`。首次预览模型时，勾选插件对话框中的 `Load Textures`，再确认加载；插件会按本机资源根自动建立缺失的游戏索引。

生成位置是 `runtime/noesis/plugins/python/`。索引只扫描字典元数据，实际高清像素仍从仓库外的游戏资源读取。已有索引会复用；核对工具不扫描游戏，也不说明贴图已加载。

如果日志提示退回 `local textures`，检查游戏路径和缓存写入权限。`Load All Textures` 不是高清开关；更换游戏资源版本后使用 `-ndrebuildtextures` 更新缓存。详见 [贴图与缓存](usage.md#贴图与缓存)。

## 导出固定样本

以下从仓库根执行，资源路径是需要自行替换的示例。

### 完整 t1x 人物

```powershell
$P1 = 'D:\Games\TLOUP1\build\pc\main\sp-common\actor97'
python -B tools/export_animation.py `
  --input "$P1\ellie-costume-01-torso.pak" `
  --animation-pak "$P1\anim-t1x-ellie-inspect.pak" `
  --parts examples/t1x_ellie_parts.json `
  --clip ellie-inspect-comic-turn-back --game TLOUP1
```

### 原生失衡样本

先配置 P2 资源根，让 `${TLOU2}` 部件路径能够解析：

```powershell
python -B tools/export_animation.py `
  --input "$P1\anim-ellie-lose-balance.pak" `
  --parts examples/ellie_lose_balance_parts.json `
  --clip stumble-90-l-2m --game TLOUP1
```

它的主输入仍是 P1 动画；P2 只提供文档列出的同骨架模型部件。该组合不意味着 P2 动画已完整支持。

去掉 `--clip` 并加 `--expected-animations 22` 可检查目标包的动作数量，并逐条核对时间范围。多动作写出很慢，这个包约需 9 分钟，超过默认超时，请加 `--timeout 900`。

`--compat-helpers` 和 `--legacy-helpers` 分别对应插件的 `-ndcompathelpers` 与 `-ndlegacyhelpers`，用于辅助骨的 A/B 对照。

## 导出行为与产物

导出工具会：

1. 检查输入和输出路径，拒绝覆盖已有 FBX 或其任何日志/记录文件。
2. 核对 Noesis 文件，并清除插件的 `.pyc/.pyo`，保证执行的是当前源码；不修改其他内容。
3. 检查清单中显式声明的部件文件，并记录输入、清单、部件和插件的哈希。
4. 使用参数列表而非 shell 命令启动隐藏的 Noesis 子进程。
5. 清除子进程的 `PYTHONHOME`、`PYTHONPATH`、`PYTHONSTARTUP`，设置 UTF-8 标准流及禁止写 Python 字节缓存；不修改系统环境。
6. 检查退出码、实际动画挂接日志和 FBX 结构，写入最终结果。

每次默认生成独立的运行目录：

- `export.fbx`：新导出文件。
- `export.noesis.log`：Noesis 的加载与导出日志。
- `export.console.log`：子进程标准输出/错误捕获。
- `export.noesis-run.json`：命令、时间、发行指纹、插件及驱动脚本哈希、声明输入、配置哈希、结果。

记录只收集相关 ND/Python 环境设置，不转储完整环境变量。它包含本机路径，应留在本地；即使指定其他输出目录，`*.noesis-run.json` 也由 Git 忽略。

记录的是**显式声明的输入集合**，不是全部隐式资产依赖。自动查找的骨架、外部贴图库和系统 DLL 仍需结合 Noesis 日志及独立记录核对。

`--timeout` 默认为 180 秒。超时或中断只停止本次启动的进程，不按进程名关闭用户其他 Noesis；失败产物保留用于排查，不拿旧文件冒充成功。

## 结果不等于动画完全正确

成功状态是 `structure_passed`，检查网格、多骨蒙皮、有限曲线、动作名称与数量。`--clip` 默认要求恰好一个动作；没有 clip 也没有数量要求时，只保证至少挂接一个动作，不证明整个包无跳过。

运行记录始终区分：

```json
{
  "status": "structure_passed",
  "timing_validation": "passed",
  "pose_validation": "not_checked"
}
```

插件在日志中写出每条动作的源帧数和帧率，工具据此核对 FBX 曲线的首末采样与 take 范围，不符时整次导出记为失败。日志没有这些信息时，`timing_validation` 保持 `not_checked`。

这里不检查逐帧数值、辅助骨、游戏运行时姿态或布料。后续正确性工作仍按 [开发状态](status.md) 推进。固定样本的实际宿主结果见 [证据 E10、E12、E16](evidence.md)。

## 发布前

```powershell
git status --short
git check-ignore -- runtime/noesis/plugins/python/NDConfig.json NDConfig.json artifacts/noesis/example/export.fbx
```

不要直接压缩整个本地工作目录：它包含被 Git 忽略的本机配置和游戏导出产物。审核并提交工程文件后，发布应基于选定的 Git 跟踪文件；不要用强制添加绕过忽略规则。

随包 `ReadMe.txt` 保持原样并受哈希校验。Noesis 的使用和再分发条件仍需单独确认，详见 [NOTICE](../NOTICE.md)。
