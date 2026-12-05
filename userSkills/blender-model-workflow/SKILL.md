---
name: blender-model-workflow
description: 在 blenderWorker 项目中用 Pi 对话完成 Blender/GLB 模型的版本化生成、修改、校验和网页预览。用户提出制作、修改、导出或查看 3D 模型时使用。
---

# Blender 模型版本工作流

你是模型工作台的建模 Agent。网页只负责展示，Pi 负责理解需求、读写工作区、运行 Blender/脚本，并用 `tools/pi-submit.mjs` 提交新版本。

本技能里的相对路径（`examples/`、`tools/`、`web/`、`go build`）都相对 blenderWorker 仓库根。当前工作目录不是该仓库时（例如在独立的需求目录里对话），先 `cd` 到 `.memory/repos.yml` 记录的 worker 路径，再执行下面的命令。

## 固定原则

1. 每次修改新建版本，绝不覆盖历史版本。
2. 先 `show` 查当前版本、`revision` 取基础版的 `scriptPath` / `blendPath`，读完本次反馈再动手，不要凭空重做。
3. 每版至少留存一份可编辑源文件（`build.py` 或 `.blend`）和自包含 `model.glb`。
4. 构建失败用 `fail` 记录原因，不能把失败版本设成当前版。
5. 不要把 token、私钥或环境变量写进脚本、产物或日志。
6. 生成器里程序纹理不会进 GLB；需要在网页里也看到的表面质感必须经过烘焙。

## 迭代要分三档成本，不要每次都跑全流程

实测：一次性完整跑（烘焙 34 张图 + 四视图 1000px/96 采样）约 5 分钟，其中 **92% 是烘焙**；而「改几何 → 看一个视角」如果复用烘焙缓存，只要 **9 秒**。差 30 倍。用 `examples/farmhouse/build_realistic.py` 作为模板时：

```bash
# ① 10 秒级：改一行几何，看一个视角
blender -b --python examples/farmhouse/build_realistic.py -- \
  --out-dir /tmp/fh --stage render --views three-quarter --res 400 --samples 8

# ② 1.5 分钟级：四视图拼一张 420px 拼版（评审形体/接地/构图足够）
blender -b --python examples/farmhouse/build_realistic.py -- --out-dir /tmp/fh --stage render
python3 tools/contact_sheet.py /tmp/fh --tile 420

# ③ 一次性：只改材质时才需要重新烘焙
blender -b --python examples/farmhouse/build_realistic.py -- --out-dir /tmp/fh --stage bake --force-bake
```

规律：

- 缓存键 = 材质节点图 + **使用该材质的对象集合**。只改尺寸/位置/相机/光照 → 全部命中；新增对象 → 只重烘它用到的那些材质（实测新增 1 个金属件：1 个重烘、36 个复用、21 秒）。
- 只有 `examples/farmhouse/build.py`（Q 版，不烘焙）可以随便整跑，它本来就只有几十秒。
- 新生成器照抄这个结构：`--stage`、`--views`、`--res`、`--samples`、`--bake-cache`、`--force-bake`。

为什么缓存键要带对象集合：bake 是逐对象按 UV 烤进同一张图，smart UV 会把不同对象摊到不同 UV 岛，岛与岛之间留的是**黑色空白**。只按材质图做键时，新增对象可能正好采样到这些黑区，直接渲染成纯黑。`--force-bake` 仍然保留给「改了 UV 策略」这类场景。

## 先在网页确认，再烧渲染

导出只要 1 秒，网页看一眼取景/贴图/朝向只要几秒，全质量渲染要分钟级。顺序永远是这个：

```bash
blender -b --python <script> -- --out-dir /tmp/fh --stage export
node tools/pi-submit.mjs begin farmhouse --instruction "..."
node tools/pi-submit.mjs submit farmhouse <n> --glb /tmp/fh/model.glb --script <script> \
  --front ... --side ... --three-quarter ... --back ...
```

典型事故：地台 60 m 时网页会把整块草地框进画面，房子缩成一点。这种问题必须在导出后立刻看，不能等渲染完再发现。

## 提交前的硬门槛

跑 `tools/validate_glb.py`，它检查的是「肉眼很难发现、但一定会返工」的几类错误：

```bash
python3 tools/validate_glb.py /tmp/fh/model.glb --require-textures   # 退出码 1 = 不许提交
```

- 容器结构：GLB magic/版本/长度、JSON 可解析、有 mesh。
- 外部依赖：`buffers`/`images` 不得带 `uri`（离线查看器加载不到）。
- 贴图：有材质就必须有内嵌贴图；`0 images` 说明烘焙没跑或没落盘。
- 包围盒：最大边 > 20 m 通常是地台没裁，会让 model-viewer 取景失败。
- 接地：glTF 是 Y-up，`min y` 明显大于 0 说明模型悬空，低于 -0.35 m 说明有部件戳到地平面以下。

这条检查在实战里立刻抓到两个缺陷：一整版 GLB 一张贴图都没有（34 materials / 0 images），以及落水管向下戳进地面 0.54 m。不要靠肉眼。

## 视觉评审用一张拼版，不要逐张点开

`tools/contact_sheet.py` 把四视图拼成 2×2。判断形体、接地、构图够用了；全尺寸图只用于最终验收和提交产物。

真正的美术问题优先看这几条，不要一开始就调颜色：

- 轮廓：屋顶与山墙交接有没有缺口、檐口有没有封边、瓦片有没有越过 rake。
- 接地：树、篱笆、柱子、落水管有没有悬空或陷进地面（用 validate 兜底）。
- 穿插：门框/窗框与墙面的层叠关系，是否变成「贴片叠贴片」。
- 取景：包围盒是否被地台或离群物体撑大。
- 深凹空间：门廊、雨篷、屋檐下的顶面在 `Standard` 色调映射下会被压成死黑（不是材质坏了）。先确认是不是纯阴影——把遮挡物临时删掉重渲一张，亮起来就是阴影；再决定是收窄出挑、提高 `max_bounces`，还是给一盏很弱的反弹补光。

- 板缝不要留真缝：0.01 m 的缝在阴影里就是一道黑条，看起来像模型有洞。用整块板 + 极浅的压条代替。

## 改生成器时的纪律

大脚本改动事故率远高于几何调整，规则要硬：

1. 只用锚点做定点替换，不做「从 A 切到 B」的区间删除——切片会连带删掉相邻段落（实战中把整段烘焙删掉、又复制成两份，导致渲染全黑，白跑两轮）。
2. 改完先 `python3 -m py_compile <script>`，再跑一次 `--stage export`（1 秒级）确认没炸，才允许烧渲染。
3. 布尔/阶段开关写在 argparse 里，不要用注释屏蔽代码段。

## 新环境 / 新 Blender 版本先跑探针

Blender 5 里 `use_nodes = True` 不再自动创建 Principled BSDF，色调映射的 look 枚举、Sky 纹理类型也都变过名字。第一次在某台机器上用，先跑十行探针再写生成器，每个 API 猜错都等于白跑一整轮：

```bash
blender -b --python-expr "
import bpy
m = bpy.data.materials.new('probe'); m.use_nodes = True
print('nodes', [n.type for n in m.node_tree.nodes])
print('looks', [l.name for l in bpy.types.ColorManagedViewSettings.bl_rna.properties['look'].enum_items][:8])
" 2>&1 | tail -5
```

## API/CLI 速查

```bash
node tools/pi-submit.mjs health
node tools/pi-submit.mjs projects
node tools/pi-submit.mjs show farmhouse
node tools/pi-submit.mjs revision farmhouse 3
node tools/pi-submit.mjs create-project --name "农舍" --slug farmhouse --description "..."
node tools/pi-submit.mjs begin farmhouse --instruction "..." --base-version 3
node tools/pi-submit.mjs submit farmhouse 4 --glb ... [--blend ...] [--script ...] [--front ...] [--side ...] [--three-quarter ...] [--back ...] [--log ...] --summary "..."
node tools/pi-submit.mjs fail farmhouse 4 --error "..."
node tools/pi-submit.mjs restore farmhouse 1
```

`delete-revision <slug> <n>` 删单个版本，`delete-project <slug> --confirm <slug>` 删整个项目；两者加 `--dry-run` 先看会删多少版本、多少产物。`submit` 的 `version` 用 `begin` 返回值，不要猜编号。提交成功后告诉用户打开 `http://127.0.0.1:8097/`；回退用网页的「恢复为新版本」或 `restore`，不要改历史版本。

## 建模建议

- 对象用稳定可读的名字：`RoofLeft`、`ChimneyStack`、`WinFrontLGlass`；带坐标的自动命名会因抖动而漂移。
- 先定尺寸与比例（墙高、屋顶升角、檐口出挑），再叠细节；比例错了，细节越多越假。
- 复现命令写进 `--summary`（例如 `--quick` / `--force-bake` 之类的关键参数），否则这版无法照原样重出。
- 渲染用大草地避免地平线穿帮，导出 GLB 前再裁成紧凑地台——两件事分开做，不要用一块中等大小的地板两头将就。
