# Blender Worker · 模型版本工作台

在 **Pi** 中提需求和生成模型，在本机网页预览、并排对比或恢复旧版。不需要安装 Blender 就能跑通首版；Go 不调用模型 API、不执行收到的脚本，Recorder 不参与。

## 启动

需要 Go 1.22+、Node.js 22+（提交 CLI）。不需要数据库：项目和版本存成 JSON 文件，和模型产物放在同一个数据目录里。示例生成器使用 Python 3.9+ 的标准库。

```sh
cd /Users/driver/Workplace/git/blenderWorker
go run .
```

打开 [http://127.0.0.1:8097/](http://127.0.0.1:8097/)。配置项：`BW_DATA`（默认 `./data`）、`BW_ADDR`（默认 `127.0.0.1:8097`）；若修改 HTTP 端口，CLI 同步设置 `BLENDER_WORKER_URL`。第一版只用于本机，不要反向代理到公网。

数据目录只有一个写者：启动时对 `data/.lock` 加排他锁，第二个实例会直接退出。整个工作台就是这一个目录，`cp -a data/` 或 `rsync` 就是完整备份。

## 在 Pi 中迭代

在项目目录打开 Pi，使用 `/skill:blender-model-workflow`，例如「在罗马士兵最新版的基础上把羽饰改成蓝色，保持其他部件不变」。如当前会话尚未加载项目技能，信任该项目后执行 `/reload`。新工作副本可用 `mkdir -p .agents/skills && ln -s ../../userSkills/blender-model-workflow .agents/skills/blender-model-workflow` 建立本地链接；技能源在 `userSkills/blender-model-workflow/`。

也可直接用 CLI 验证。下面以空数据库为例，提交时用 `begin` 实际返回的 `version`：

```sh
node tools/pi-submit.mjs health
node tools/pi-submit.mjs create-project --slug roman-soldier --name 'Q 版罗马士兵'
work=$(mktemp -d)
python3 examples/roman-soldier/build.py "$work/red.glb"
node tools/pi-submit.mjs begin roman-soldier --instruction '创建红羽饰的初版'
node tools/pi-submit.mjs submit roman-soldier 1 --glb "$work/red.glb" \
  --script examples/roman-soldier/build.py --summary '红色羽饰 · 运行脚本时不加额外参数'
python3 examples/roman-soldier/build.py "$work/blue.glb" --blue-plume
node tools/pi-submit.mjs begin roman-soldier --base-version 1 --instruction '只把羽饰改成蓝色'
node tools/pi-submit.mjs submit roman-soldier 2 --glb "$work/blue.glb" \
  --script examples/roman-soldier/build.py --summary '蓝色羽饰 · 生成参数 --blue-plume'
```

`projects` 列出项目，`show <slug>` 查询当前版，`revisions <slug>` 列出历史，`revision <slug> <n>` 查询详情。删除用 `delete-revision <slug> <n>` 和 `delete-project <slug> --confirm <slug>`（必须把 slug 重复一次），加 `--dry-run` 只打印会删掉多少版本、多少产物、多少字节。`submit` 必须附一份 `.py`（`--script`）或 `.blend`（`--blend`）；可附 `--front`、`--side`、`--three-quarter`、`--back` PNG 或 `--log`。构建失败可用 `fail <slug> <n> --error '失败原因'` 记录。服务器拒绝校验不合格的文件，版本仍为待提交，Pi 可以修好后重交该待提交版或将它标为失败。服务端只做容器级检查，提交前还应实际预览候选模型。示例用本地 model-viewer，不依赖 CDN；带 Draco 或 KTX2 等压缩扩展的 GLB 不在首版离线验收范围内。

## 网页

单页、无构建步骤，`go:embed` 进二进制（改了 `web/` 必须重新 `go build` 再重启）。

- **3D 模型 / 渲染图** 双视图。渲染图页直接铺开该版上传的四张 Blender 渲染图，点开可看大图。
- **视角预设**：正面 / 斜侧 / 侧面 / 背面 / 俯视，与生成器的四张渲染图一一对应，便于核对「Blender 里看到的」和「浏览器里看到的」是否一致。
- **对比**：并排或叠加。叠加模式拖分割线，两个视图共享相机，因此能逐像素看出同一栋房子改了什么。
- **版本历史**：每个版本带缩略图、状态（生成中 / 可预览 / 失败）、相对时间；旧版可直接「恢复」。
- **模型统计**：三角面、网格数、内嵌贴图数、GLB 体积，从 GLB 的 JSON chunk 读出，不额外下载。
- `?project=<slug>` 可分享；SSE 推来新版本时会提示并自动切换。

## 版本规则

- 版本从 `pending` 转为 `ready` 或 `failed`，结束后不可覆盖。按编号最大的 `ready` 版决定当前版，因此较早的上传即使较晚完成也不会顶掉后续成功版。
- 网页默认跟随当前版（SSE）；点击历史版的「查看」会固定在该版。「恢复为新版本」会复制旧版引用成为一个新版本，不覆盖任何历史文件。也可用 `restore <slug> <n>`。
- 元数据是 `data/projects/<slug>/` 下的 JSON（`project.json` 与每条版本一个 `revisions/000NN.json`），产物在 `data/<artifact-key>/`。两者都在同一个目录里，备份只拷 `data/`。
- 删除版本只移除记录；产物目录是引用计数的，被「恢复」出来的多个版本共用同一个目录，只有最后一个引用消失时才真正删盘。删项目会连同它的全部版本一起清掉，并回收不再被任何项目引用的产物。`pending` 的版本不能删。启动时也会扫一次孤儿目录。

## 示例生成器

`examples/` 下有两个可直接运行的生成器，都接受 `--out-dir`，写出 `model.glb`、`.blend` 预览图和源文件：

- `roman-soldier/build.py`：纯 Python 标准库拼 GLB，不需要 Blender，用于验证整条链路。
- `farmhouse/build.py`：Blender 5 无界面脚本，Q 版农舍。
- `farmhouse/build_realistic.py`：写实版农舍。几何细节（瓦屋面、石砌墙基、拼板门、百叶、檐沟）＋ 逐材质程序纹理，渲染前烘焙成内嵌贴图，因此 GLB 在网页里也有同样的表面质感；加 `--quick` 出小图快速迭代，加 `--no-bake` 跳过烘焙。

```sh
# 一次性完整跑：烘焙贴图 + 四视图 + 导出
blender -b --python examples/farmhouse/build_realistic.py -- --out-dir /tmp/farmhouse

# 只改了几何：复用烘焙缓存，出单个 400px 视角（实测 9 秒）
blender -b --python examples/farmhouse/build_realistic.py -- \
  --out-dir /tmp/farmhouse --stage render --views three-quarter --res 400 --samples 8

# 只改了材质：强制重新烘焙
blender -b --python examples/farmhouse/build_realistic.py -- --out-dir /tmp/farmhouse --stage bake --force-bake
```

烘焙占完整一次运行的大头（34 张图约 3 分钟），所以按材质节点图哈希缓存在 `.cache/bake/`；只有材质变了才需要重算。渲染用大草地避免地平线穿帮，导出 GLB 时自动裁成 12 m 的紧凑地台，网页自动取景才不会把房子缩成一点。

## 工具

```sh
# 提交前硬门槛：容器结构、外部依赖、内嵌贴图、包围盒、接地
python3 tools/validate_glb.py /tmp/farmhouse/model.glb --require-textures

# 四视图拼一张 2×2，用来做形体/构图评审
python3 tools/contact_sheet.py /tmp/farmhouse --tile 420

# Pi 侧提交（--glb 必填，--script/--blend 至少一个）
node tools/pi-submit.mjs submit farmhouse 4 --glb ... --script ... --summary "..."
```

`validate_glb.py` 抓的是肉眼很难发现但一定会返工的错误：一整版 GLB 没有内嵌贴图、地台过大让网页把房子缩成一点、落水管向下戳进地面半米。

## 验证

`go test ./...` 运行容器校验、静态路由与文件存储的完整工作流测试（含删除、引用计数回收、单写者锁）。测试只用临时目录，不依赖任何外部服务。

内置视图控件：`@google/model-viewer` 4.0.0，原始许可见 `third_party/model-viewer-LICENSE`。
