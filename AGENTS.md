# blenderWorker 工作规则

这是模型版本工作台：Pi 是第一版的建模入口，Go 负责本地 HTTP API、文件存储的元数据、产物保存和网页预览。

## 目录职责

- `main.go`：进程启动、数据目录与写锁、HTTP 服务生命周期。
- `store.go`：文件存储的项目/版本模型、原子写入、引用计数删除与孤儿回收。
- `http.go`：只读/版本创建/删除 API 和产物下载。
- `artifacts.go`：Pi 提交产物的校验与原子发布。
- `web/`：网页端版本列表、预览和对比。
- `tools/pi-submit.mjs`：Pi 提交与删除版本的唯一 CLI 入口。
- `tools/validate_glb.py`：提交前的确定性校验（容器/贴图/包围盒/接地）。
- `tools/contact_sheet.py`：四视图拼版，视觉评审用。
- `tools/clean_work.py`：列出/清理 `data/work/` 草稿。
- `data/<artifact-key>/`：服务端保存的模型产物；不要提交 Git。
- `data/work/<slug>/`：生成器与草稿产物，一次需求一个目录，可整目录删除；不要提交 Git。

Pi 建模工作流（技能、记忆、规则）不在这里，在需求工作区 `../codex/建模/`；本仓库只管工具和存储。

## 本地运行

不需要数据库，直接运行：

```bash
go run .
```

默认只监听 `127.0.0.1:8097`。通过 `BW_DATA`、`BW_ADDR` 修改配置。

## 存储

- 元数据是 `data/projects/<slug>/project.json` 和 `data/projects/<slug>/revisions/000NN.json`，产物是 `data/<artifact-key>/`，两者在同一个目录里，备份只拷 `data/`。
- 单个进程写：启动时对 `data/.lock` 加排他锁，第二个实例会退出。不要绕过锁手工改 JSON。
- 版本记录用临时文件 + `rename` 原子替换；版本号在互斥锁内分配，不重号。
- 产物目录按引用计数回收：`restore` 出来的多个版本共用同一目录，删到最后一个引用才真正删盘。
- `data/` 下只认 24 位十六进制目录名；其他名字一律不碰。

## 版本红线

- 不覆盖已存在的版本；每次修改都创建新版本。
- 删除是显式操作：版本可以删（`pending` 除外），项目删除必须重复一次 slug；`--dry-run` 先看影响面。
- 浏览器只读预览，写操作限同源的「恢复为新版本」和「删除」；不提交脚本、不直接调用 Pi。
- Pi 通过本机 CLI 登记产物；提交自包含的 GLB 2.0（含内嵌贴图）以及 `.py` 或 `.blend` 可编辑源文件。
- 失败版本保留记录，不影响上一版 `ready` 版本。
