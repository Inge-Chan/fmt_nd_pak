# 架构与调用链

## 工程边界

这是 Noesis 的 PAK 插件，不是独立渲染器或通用游戏解包器。系统 Python 下的测试可以验证解码和部分接线，但真实模型构建与 FBX 写出仍依赖 Noesis。

```text
Noesis 打开 PAK
  registerNoesisTypes / pakCheckType
  pakLoadModel
    PakFile.readPakHeader
      页表 / 指针修复 / 资源项
    PakFile.readPak
      JOINT_HIERARCHY / GEOMETRY_1 / 材质描述
    NDAnimReader.read
      嵌套 ANIM 资源 / 目标 SkelID / 分段命令流
    骨架选择 + 模型部件清单
    PakFile.loadGeometry
      顶点 / 索引 / 蒙皮 / 可选贴图
    buildNoesisAnims
      decodeSegmentFrames → boneMap → 父局部 TRS
      DeformationRig.bake → JointProgram.run → 辅助骨键值
    NoeModel + NoeKeyFramedAnim
  Noesis 预览 / 宿主 FBX 写出
```

## 模块

### `fmt_nd_pak.py`

Noesis 注册、GUI、路径配置接入、模型加载和旧 PAK 回写集中在这里。

- `readPakHeader()` 建立页表、指针修复表并定位资源。
- `checkResItem()` 识别骨架、几何与 VRAM 描述。
- `readPak()` 读取骨架、网格描述符和材质。
- `loadGeometry()` 将顶点流、索引和权重交给 `rapi.rpg*`。
- `loadVRAM()` 读取贴图，去掉 PC 版布局的行末补齐；P2 先由 `hasTiledTextures()` 判断是不是 PS4 平铺数据。
- `pakLoadModel()` 组织主包、基础骨架、附加部件与动画包。
- `pakWriteModel()` 是 PAK 注入路径，**不是 FBX 导出器**。

游戏识别用于选择资源根目录；二进制布局还由包头和资源版本判断。不能用游戏路径的名字代替二进制版本识别。

### `inc_nd_anim.py`

活动路径只有一套分段解码：

```text
read → readClipHeader → readSegments
     → decodeSegmentFrames
     → _keyFramedBonesFromDecode → buildNoesisAnims
```

`NDAnimClip` 保存 clip 元数据及分段；`NDAnimSegment` 按命令顺序保存 KeyCache 装载、解码和散射操作，同一段可以多次装载。早期的单槽解码、位宽三等分和扫描绑定姿势猜测路径已删除。

ANIM 可能嵌套在顶层资源内部，因此动画读取使用经过多个字段约束的资源头哨兵扫描，不只遍历 PAK 顶层 login table。

### `inc_nd_skeleton.py`

从受支持的骨架头读取全量逆绑定矩阵，恢复绑定空间，并把辅助骨烘焙成普通局部 TRS。`DeformationRig.useProgram()` 启用骨架自带的关节程序；程序含有不支持的指令，或在绑定姿势下得不到绑定位置时，保留 twist 与肩带的近似约束，原因写入 `programIssue` 和日志。

导出的层级与源层级有三处不同，目的是让结果只用普通 TRS 就能表达：

- `X_helper` 挂在主骨 `X` 下，没有父级的辅助骨挂在根骨下。
- 被拉伸的辅助骨不带子骨，它的子骨挂到上方第一个不拉伸的关节。
- 以负缩放制作的辅助骨，在绑定和每个姿势中同时翻转对应轴。蒙皮结果不变，但宿主写 FBX 时会丢掉负号。

### `inc_nd_rig.py`

解码并运行骨架自带的关节程序，只依赖标准库，不知道宿主的存在。`JointProgram` 把整个程序译成一串无参数的步骤，共用一块平铺的浮点内存；`limit()` 只保留目标骨骼需要的步骤，并返回真正有影响的动画关节。格式见 [动画格式](animation-format.md) 第 8 节。

### `inc_nd_modelparts.py`

部件清单支持 `file`、`meshPrefixes`、`boneSuffix`、`attachTo`。显式附挂部件会保留自己的骨架并连接到主模型，不能把独立布料骨号直接当主骨架骨号使用。

### `inc_nd_config.py`

不依赖 Noesis，可独立测试。负责本地 JSON/环境变量、配置根优先的游戏识别，以及 `${TLOU2}/...` 等部件路径解析。

## 关键不变式

1. 带 fixup 的零偏移是合法的页起始地址，不是空指针。
2. KeyCache 槽、段内关节号、全局动画关节号与模型骨号是不同概念。
3. `boneMap` 将动画 xform 顺序映射到模型骨列表。
4. 动画 TRS 是父局部空间；骨列表经过 `multiplyBones` 后是世界空间。
5. 文件位置、模型变换与关键帧必须使用一致的 `GlobalScale`。
6. 动画 SkelID 必须与实际目标骨架匹配；部件本身也需要独立核对兼容性。
7. 辅助骨烘焙不能通过修改主骨键值或原始权重掩盖错误。
8. 缩放键必须用 `NOEKF_SCALE_TRANSPOSED_VECTOR_3`。普通向量类型把缩放乘在父级一侧，非均匀缩放的骨骼会被剪切。

## 验证适配层

`tests/support/pak_reader.py` 与 `skeleton_reader.py` 是独立的最小读取器，用于读取本地样本和核对绑定数据；`noesis_stub.py` 仅模拟关键帧容器。

这种隔离让测试不依赖 Noesis 二进制，但不覆盖宿主采样、GUI 和真实 FBX 写出。`tools/` 从已有 FBX 检查另一层事实，同样不能替代游戏运行时真值。

## 本地宿主驱动

插件源码直接放在 `runtime/noesis/plugins/python/`，与 Noesis 自带的脚本同目录，只有这一份。`tools/noesis_runtime.py` 用文件名区分两者：Noesis 的发行文件必须匹配 `runtime.lock.json`，本项目的插件文件由 Git 管理版本，本机配置与缓存留在忽略规则里。

`tools/check_runtime.py` 核对这些文件，`tools/export_animation.py` 启动新 Noesis 子进程，保存声明输入/工具版本及实际导出结果。工具运行在系统 Python，不属于内嵌 Python 3.2 的插件代码。

该层在 `structure_passed` 之外，把每条动作的首末采样与 take 范围和插件日志中的源帧数、帧率对照，写入 `timing_validation`；姿态仍标记为 `not_checked`。操作说明见 [运行时文档](runtime.md)。

## 暂不重构的部分

上游模型读取和 PAK 注入仍有较大的单文件实现；`dialogOptions`、`gameName`、`ResItemPaddingSz` 等仍是全局状态。此次没有在缺少 U4/TLL 广泛回归时重写这些分支。

后续可逐步把每个包的布局状态移入实例，但应先补混合包与宿主回归，再拆模块，避免工程整理与算法修改混在一次变更中。
