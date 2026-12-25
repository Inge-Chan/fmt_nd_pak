# fmt_nd_pak

Naughty Dog `.pak` model and animation plugin for Rich Whitehouse's Noesis.

基于 alphaZomega 的 v1.53 插件继续开发，由 Inge 维护。当前重点是《最后生还者 Part I》的动画解码、原生骨架与模型部件组合，以及 FBX 正确性验证。

> **开发中，非全资源兼容承诺。** 受测的身体与脸部动画已能驱动蒙皮模型，FBX 的帧数、采样时刻和 take 范围已与源动画对齐；尚未对照游戏运行时姿态。美末 1 的辅助骨按骨架自带的关节程序求值，与游戏自身的求值代码逐项对照一致；布料、头发、背包惯性和运行时 IK 不模拟。完整边界见 [开发状态](docs/status.md)。

## 仓库内容

| 路径 | 内容 |
|---|---|
| `fmt_nd_pak.py` | Noesis 入口、PAK/模型/材质读取、GUI 和既有 PAK 回写路径 |
| `inc_nd_anim.py` | 动画资源、命令流、KeyCache 和关键帧构建 |
| `inc_nd_skeleton.py` | 逆绑定矩阵、辅助骨烘焙与近似约束 |
| `inc_nd_rig.py` | 骨架自带关节程序的解码与求值 |
| `inc_nd_modelparts.py` | 部件清单、网格过滤和附挂骨架 |
| `inc_nd_config.py` | 本地配置、游戏识别和路径解析 |
| `NDPartPresets.json` | 可发布的 GUI 部件预设，仅含名称与规则 |
| `examples/` | 命令行部件清单，不含模型数据 |
| `tests/` | 合成测试及可选的本地真实样本回归 |
| `tools/` | 通用 FBX 结构与蒙皮检查工具 |
| `runtime/noesis/` | 锁定的 Noesis 4.474 原始文件；部署进去的插件、本机配置和缓存不入 Git |
| `runtime.lock.json` | 上述文件的版本和指纹 |
| `docs/` | 使用、格式、证据、开发状态与 AI 辅助逆向案例 |

**Git 发布内容不包含** 游戏 PAK/PSARC、导出的 FBX 与贴图、内存转储、临时实验脚本或个人配置。真实样本由使用者在仓库外自行准备，产物放在工程内的忽略目录。Noesis 是 Rich Whitehouse 的免费非商业软件，按原样附带，条款见其 `ReadMe.txt` 和 [NOTICE](NOTICE.md)。

## 支持范围

| 范围 | 当前定位 |
|---|---|
| TLOU Part I PC | 主要开发与回归对象；覆盖文档列出的模型及动画样本 |
| TLOU Part II | 保留既有读取路径，增加特定 v57 模型/蒙皮样本验证，修正 PC 版贴图；不承诺动画全面支持 |
| Uncharted 4 / The Lost Legacy | 保留上游功能；本轮没有重新完成这些游戏的真实资源验收 |
| FBX 导出 | 由 Noesis 宿主写出；导出工具核对结构与源时序，不代表姿态已对照游戏 |
| PAK 回写 | 独立的旧功能路径；v57 明确禁止回写，不等于 FBX 导出被禁用 |

## 本地运行时

仓库自带锁定的 Noesis 4.474。克隆后部署一次插件就能使用 `runtime/noesis/Noesis64.exe`：

```powershell
python -B tools/setup_runtime.py
python -B tools/setup_runtime.py --check
```

工具先核对 Noesis 的文件指纹，再把当前插件复制进去，并保护已有本地修改。它不会下载或自动接受其他版本。修改插件源码后重新运行第一条。

本机资源路径可放在根目录的 `NDConfig.json`，该文件由 Git 忽略并随插件部署；首次从模板创建，已有配置不要覆盖。以后用 `tools/export_animation.py` 启动新宿主导出、保存日志与结构检查结果。

首次 GUI 预览勾选 `Load Textures` 后，插件会从配置的游戏资源根自动建立缺失的高清贴图索引，不需要复制旧环境缓存。`Load All Textures` 控制额外贴图通道，不是高清开关；排查方法见 [贴图与缓存](docs/usage.md#贴图与缓存)。

完整步骤和命令见 [固定运行时与导出](docs/runtime.md)。不采用这套工具时，也可以按下一节手动安装。

## 手动安装

1. 单独准备 [Noesis](https://richwhitehouse.com/index.php?content=inc_projects.php&showproject=91)。本项目历史宿主验证使用 4.474，所附 Python 运行时为 3.2.1。
2. 关闭 Noesis，备份原有同名插件。
3. 将六个根目录 Python 文件及 `NDPartPresets.json` 复制到 Noesis 的 `plugins/python/`：`fmt_nd_pak.py`、`inc_nd_anim.py`、`inc_nd_skeleton.py`、`inc_nd_rig.py`、`inc_nd_modelparts.py`、`inc_nd_config.py`。
4. 将 `NDConfig.example.json` 复制到同一目录并命名为 `NDConfig.json`，填写自己的资源根目录。不要覆盖已有个人配置，也不要提交它。
5. 重启 Noesis。不要把 `tests/`、`tools/` 或整个仓库直接塞进插件加载目录。

配置示例：

```json
{
  "version": 1,
  "defaultGame": "TLOUP1",
  "baseDirectories": {
    "U4": "",
    "TLL": "",
    "TLOUP1": "D:/Games/TLOUP1/build/pc/main",
    "TLOU2": "D:/Games/TLOU2/build/pc/main"
  }
}
```

这里是包含 `sp-common` 等目录的资源根，不是 `actor97`，也不是游戏可执行文件所在目录。插件输入是已提取的 PAK，本仓库不附带 PSARC 解包工具。

也可以只设置启动 Noesis 的进程环境：

```powershell
$env:ND_TLOUP1_ROOT = 'D:\Games\TLOUP1\build\pc\main'
$env:ND_TLOU2_ROOT = 'D:\Games\TLOU2\build\pc\main'
```

环境变量覆盖 JSON；`-ndgame` 可显式指定游戏，避免依赖文件名猜测。更多选项、缓存重建和预览步骤见 [使用说明](docs/usage.md)。

## 开发验证

单元测试与文件检查工具使用系统 Python 3.8+ 和标准库，不需要安装 Noesis，也不需要下载第三方测试依赖；真实导出工具需要 Windows 和锁定的本地宿主。运行时插件仍以旧宿主 Python 为目标，不要把工具使用的现代语法带进插件。单元测试与宿主验收是不同层次。

```powershell
python -B -m unittest discover -s tests -v
```

不设置样本根时，真实资源测试会明确跳过；这不能写成“真实样本全部通过”。

```powershell
$env:ND_ANIM_TEST_ROOT = 'D:\Games\TLOUP1\build\pc\main\sp-common\actor97'
$env:ND_MODEL_TEST_ROOT = 'D:\Games\TLOU2\build\pc\main\sp-common\actor97'
python -B -m unittest discover -s tests -v
```

当前受测动作集为 157 条 t1x 普通检视动作、22 条失衡动作与 98 条脸部动作。测试层次、样本名称与结果口径见 [验证说明](docs/validation.md) 和 [证据索引](docs/evidence.md)。

## 文档导航

- [架构与调用链](docs/architecture.md)
- [固定运行时与导出](docs/runtime.md)
- [动画格式与已确认规则](docs/animation-format.md)
- [开发状态与待办](docs/status.md)
- [AI 辅助逆向案例稿](docs/case-study.md)
- [研究方法与实验记录模板](docs/research-methods.md)
- [此次工程整理说明](docs/migration.md)
- [贡献与发布检查](CONTRIBUTING.md)

源码沿用的上游署名、宿主边界与许可待确认事项见 [NOTICE](NOTICE.md)。本次整理不替上游代码或第三方素材授予新许可证。
