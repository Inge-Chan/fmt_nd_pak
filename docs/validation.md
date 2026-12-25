# 验证层次与本地回归

## 不同层次不能互相替代

| 层 | 检查对象 | 当前入口 |
|---|---|---|
| 合成规则 | 分量位宽、PCA、swap、坏 clip 隔离、配置等 | `python -B -m unittest discover -s tests -v` |
| 真实输入 | 本地 PAK、骨架、蒙皮和确定的动作集合 | 设置样本环境变量后运行同一命令 |
| 迁移等价 | 新旧解码器的时间、键值和骨号 | 本次迁移对照记录，见证据 E07 |
| 宿主接线 | 真正的 Noesis 模型构建与写出 | `tools/export_animation.py` 与固定本地运行时；不由 stub 测试覆盖 |
| FBX 结构 | 网格、多骨蒙皮、动作名、有限曲线 | `tools/check_fbx_animation.py` |
| 蒙皮关联 | 真实 FBX 权重和骨链 | `tools/fbx_skin_audit.py` |
| 辅助骨 | 关节程序的各类指令、绑定姿势与动作中的结果 | `tests/test_joint_program.py`；与游戏求值代码的数值对照见 E16，不随仓库发布 |
| 源时序 | 每条动作的首末采样、take 范围与源帧数/帧率 | `tools/export_animation.py` 自动核对，写入 `timing_validation` |
| 数值与姿态 | 逐帧数值、蒙皮顶点、独立导入求值和运行时对照 | 抽样记录见 E12、E16；不能被结构或时序 PASS 代替 |

## 无游戏资源

从仓库根执行，系统 Python 3.8+，仅使用标准库：

```powershell
python -B -m unittest discover -s tests -v
```

没有配置资源根时，真实资源测试使用 unittest 的 skip 机制；不是自动下载样本，也不从固定个人目录偷取资源。

## 有本地真实资源

```powershell
$env:ND_ANIM_TEST_ROOT = 'D:\Games\TLOUP1\build\pc\main\sp-common\actor97'
$env:ND_MODEL_TEST_ROOT = 'D:\Games\TLOU2\build\pc\main\sp-common\actor97'
python -B -m unittest discover -s tests -v
```

测试根是 `actor97`，与安装配置的 `build/pc/main` 资源根层级不同。资源目录可以放在任何位置，但文件名与受测布局需要匹配。

设置了环境变量但缺少资源会报错，而不是把错误算成跳过。

## 样本依赖

### P1 动画与骨架

- `anim-t1x-ellie-inspect.pak`
- `t1x-ellie-skel.pak`
- `anim-ellie-lose-balance.pak`
- `ellie-skel.pak`
- `anim-ellie-t1x-facial.pak`
- `anim-tommy-t1x-facial.pak`、`t1x-tommy-skel.pak`
- `base-male-skel.pak`、`base-female-skel.pak`
- `prop-backpack-ellie-skel.pak`、`craft-backpack-ellie-skel.pak`
- `t1x-joel-skel.pak`、`infected-skel.pak`、`dog-skel.pak`、`abby-skel.pak`

脸部包期望 98 条带分段数据的动作，其中普通 38 条、增量 60 条。检视集合先过滤 `1AE94937` 且排除增量动作，期望 157 条。失衡目标包期望 22 条，全部为 `AA644C88`，其中 4 条 15 fps、18 条 30 fps。

### P1 服装检查

- `ellie-costume-01-torso.pak`
- `ellie-shirt-01-u1-g3-v1.pak`
- `ellie-arms-01-u1-g1-v1.pak`
- `ellie-body-01-u1-g2-v1.pak`

这四个资产测试验证配套上衣、长袖、双手和腰部补片，不等于读取并验收了完整 GUI 预设里的每一个部件。

### P2 原生失衡模型

- `ellie-farm-explore-tshirt-body.pak`
- `ellie-farm-explore-tshirt.pak`
- `ellie-farm-head.pak`
- `ellie-patrol-hair.pak`

筛选规则来自 [部件清单](../examples/ellie_lose_balance_parts.json)。测试核对 v57、SkelID、网格字段、原始权重和法线重算指针。

## 测试清单

| 文件 | 项数 | 范围 |
|---|---:|---|
| `test_animation_pipeline.py` | 37 | 编码、多次装载、骨骼与浮点通道、过滤、宿主采样规则、增量标志与叠加、排序与 5 项真实资源检查 |
| `test_joint_program.py` | 21 | 合成的关节程序、镜像与拉伸的辅助骨、程序被拒绝时的回退及 4 项真实骨架检查 |
| `test_deformation_helpers.py` | 27 | 矩阵、绑定、零缩放与重名关节、近似 twist 与肩带约束及 7 项真实骨架/动画检查 |
| `test_lose_balance_sample.py` | 7 | v55/v57 布局及 4 项真实模型/动作检查 |
| `test_outfit_parts.py` | 5 | 真实服装资产身份、覆盖区域与权重 |
| `test_part_presets.py` | 8 | GUI/CLI 预设一致、去重与清单校验 |
| `test_config.py` | 15 | 配置、游戏识别、路径与跨游戏部件根解析 |
| `test_skeleton_selection.py` | 17 | SkelID 读取、按 ID 选骨架、导入对话框与布局标志还原 |
| `test_fbx_timing.py` | 6 | 合成 FBX 的逐 take 时间读取与源时序核对 |
| `test_texture_index.py` | 17 | 不依赖宿主的合成字典索引接线检查 |
| `test_texture_layout.py` | 10 | 按格式合成的贴图：字节数、去补齐、平台判断与加载时的取舍 |
| `test_noesis_runtime.py` | 18 | 合成发行文件、指纹、部署、备份、路径边界和受管字节码清理；随仓库保存的 Noesis 与锁文件一致 |
| `test_noesis_export.py` | 14 | 输出保护、日志/数量/时序检查、失败记录、进程超时和导出驱动接线 |

当前共 202 项，其中 25 项需要本地真实资源。早期 74、102、115、156、180、200 项的记录保留为历史批次；最近一次运行见 [证据 E19](evidence.md)。

`test_joint_program.py` 的程序由 `tests/support/rig_fixture.py` 按格式现场生成，不含游戏数据。

对话框测试执行真实的对话框类，但控件是替代品，不能替代在 Noesis 界面里操作一次。

`test_texture_index.py` 使用临时合成字典替身，证明缓存组织和错误处理；`test_texture_layout.py` 的合成贴图与游戏记录的字节数一致，但像素解码由宿主完成。两者都不证明真实纹理已正确解码，真实对照见 E18。

两组 `test_noesis_*` 也使用合成运行时和受控进程替身，不执行假冒的 Noesis 二进制；只有一项核对仓库自带的 Noesis 文件，也不运行它。真实 Noesis 验证必须单独运行下述工具。

## 固定宿主的真实验证

```powershell
python -B tools/setup_runtime.py --check
python -B tools/export_animation.py --help
```

按 [运行时说明](runtime.md) 提供真实模型、动画与部件清单，工具会启动新的隐藏 Noesis 子进程，输出独立 FBX、日志及 `*.noesis-run.json`。

应同时核对记录中的发行指纹、当前插件/驱动脚本哈希、声明输入、动画名和数量。`structure_passed` 覆盖宿主导出与结构；`timing_validation: passed` 表示首末采样和 take 范围与源动作一致。两者都不表示逐帧数值或姿态已核对。

## 检查已有 FBX

```powershell
python -B tools/check_fbx_animation.py <FBX路径> --animation stumble-90-l-2m
python -B tools/fbx_skin_audit.py <FBX路径> --filter strap --top 12
```

结构工具的 PASS 仅表示有网格、多骨蒙皮、命名动作与有限曲线。输出中的 `timing` 列出每个 take 的键数、首末采样和时间范围，但它不读取源 PAK，不判断这些时间是否正确。

## 选择时序样本

帧数决定了宿主会不会丢帧，验收样本必须覆盖两类长度，不能只用 49 帧的 `stumble-90-l-2m`：

- 只丢末帧的长度：49 帧，30 fps。
- 丢两帧并全程拉伸的长度：50、51、64 帧，30 fps，例如 `stumble-90-l-1m` 和 `ellie-inspect-comic-ground-turn-back`。
- 15 fps 与 30 fps、长动作与短动作混合的整包导出。

## 选择变形样本

主骨数值正确不代表变形正确。验收变形时，在动作幅度最大的帧比较蒙皮后的顶点，并至少覆盖两类骨架：

- `t1x-ellie-skel`：手臂前伸的 `ellie-inspect-comic-ground-turn-back` 第 47 帧，检查肩、肩带和膝盖。
- `t1x-joel-skel` 或 `base-male-skel`：手指和手腕有以负缩放制作的辅助骨，Ellie 的骨架没有。

脸部动作另选一条普通的和一条增量的，例如 `facial-flinch-long-01` 与 `emotional-pose-fear-01`，后者导出时加 `--additive`。

## 选择贴图样本

高清字典里的贴图大多很宽，看不出行末补齐的问题。要检查模型包自带的小图，把资源根指向空目录再导出，例如 `ellie-head-01-u1-g1-v1.pak`，并与缩小后的高清贴图比较。

## 记录方式

分别记录 source、实际 `KeyTime`、take 元数据和独立导入结果。不能把“增加 take 长度”作为修复丢帧的唯一验收条件；帧数正确也不等于每帧时刻正确。

## 新增样本的原则

先确认身份和期望值来源，再写断言。测试数量、曲线数量、合法四元数比例和可见改善不能单独充当“正确率”。

真实输入留在仓库外；只提交最小合成反例、可复用测试代码和脱敏摘要。出现新游戏版本差异时，单独声明样本集合，不把它误报成旧算法必然错误。
