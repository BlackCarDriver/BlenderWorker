# Blender Worker · 模型版本工作台

在 **Pi** 中提需求和生成模型，在本机网页预览、并排对比或恢复旧版。仓库只包含工作台本体（Go 服务、网页、CLI、校验工具）；模型生成器属于具体需求，写在 `data/work/<slug>/` 里，不随仓库维护。

## 启动

需要 Go 1.22+、Node.js 22+（提交 CLI）、Blender 5（建模时）；不需要数据库：项目和版本存成 JSON 文件，和模型产物放在同一个数据目录里。

```sh
cd /Users/driver/Workplace/git/blenderWorker
go run .
```

打开 [http://127.0.0.1:8097/](http://127.0.0.1:8097/)。配置项：`BW_DATA`（默认 `./data`）、`BW_ADDR`（默认 `127.0.0.1:8097`）；若修改 HTTP 端口，CLI 同步设置 `BLENDER_WORKER_URL`。第一版只用于本机，不要反向代理到公网。

数据目录只有一个写者：启动时对 `data/.lock` 加排他锁，第二个实例会直接退出。整个工作台就是这一个目录，`cp -a data/` 或 `rsync` 就是完整备份。

## 在 Pi 中迭代

对话在需求工作区 `../codex/建模` 里进行：技能、记忆、规则都在那边，本仓库只提供工具和存储。技能里的命令一律回到本仓库根执行。

本仓库不存放技能源，也不建 `.agents/skills/` 链接——技能在需求工作区的 `userSkills/blender-model-workflow/`，随那边的版本管理。

也可直接用 CLI 验证。空工作台上跑一遍最小链路（生成器从技能里的骨架复制，见下节）：

```sh
node tools/pi-submit.mjs health
node tools/pi-submit.mjs create-project --slug demo --name '演示'
mkdir -p data/work/demo
cp ../codex/建模/userSkills/blender-model-workflow/references/generator-skeleton.py data/work/demo/build.py
blender -b --python data/work/demo/build.py -- --out-dir data/work/demo --stage export
node tools/pi-submit.mjs begin demo --instruction '跑通链路'
node tools/pi-submit.mjs submit demo 1 --glb data/work/demo/model.glb \
  --script data/work/demo/build.py --summary '骨架脚本，未加参数'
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

## 生成器与草稿目录

生成器不放在仓库里。一个需求一个目录：

```
data/work/<slug>/
    build.py            生成器（从技能里的骨架复制后改）
    model.glb  model.blend
    front.png  side.png  three-quarter.png  back.png
    .cache/bake/        烘焙缓存，可删可重建
```

- `data/work/` 是草稿区：工作台不读它、不进 `cp -a data/` 备份、可以整目录删除。
- 提交后，`build.py` / `model.blend` 的副本会跟着版本记录存进 `data/<artifactKey>/`，所以草稿清掉了也能用 `revision <slug> <n>` 取回 `scriptPath`。
- 新生成器从需求工作区技能里的 `references/generator-skeleton.py` 出发，它带着分阶段参数、按材质+对象+UV 的烘焙缓存、四视图、导出前删地面这几件必需品。

```sh
# 清理草稿（默认只看不删）
python3 tools/clean_work.py
python3 tools/clean_work.py --days 7 --yes
python3 tools/clean_work.py --all --yes
```

## 工具

```sh
# 提交前硬门槛：容器结构、外部依赖、内嵌贴图、包围盒、接地
python3 tools/validate_glb.py data/work/<slug>/model.glb --require-textures --require-grounded

# 四视图拼一张 2×2，用来做形体/构图评审
python3 tools/contact_sheet.py data/work/<slug> --tile 420

# 草稿目录的占用与清理（默认只列出）
python3 tools/clean_work.py

# Pi 侧提交（--glb 必填，--script/--blend 至少一个）
node tools/pi-submit.mjs submit farmhouse 4 --glb ... --script ... --summary "..."
```

`validate_glb.py` 抓的是肉眼很难发现但一定会返工的错误：一整版 GLB 没有内嵌贴图、地台过大让网页把房子缩成一点、模型塌陷成 2 cm 以下、部件戳进地面。

## 验证

`go test ./...` 运行容器校验、静态路由与文件存储的完整工作流测试（含删除、引用计数回收、单写者锁）。测试只用临时目录，不依赖任何外部服务。

内置视图控件：`@google/model-viewer` 4.0.0，原始许可见 `third_party/model-viewer-LICENSE`。
