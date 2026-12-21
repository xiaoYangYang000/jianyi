# 简忆（JianYi）FastAPI 接口文档与项目目录规划（V1.0）

- **技术路线**：方案 B —— **React Web 优先 + 统一 FastAPI 后端 + Python 核心引擎**（后端 API 完全客户端无关，后续可无缝接入 Flutter Android 端）。
- **核心目标**：为前后端并行开发提供确定的目录结构、数据契约与 REST API 规范，覆盖 7 大页面与任务清单（A01–A11 / B01–B14）。

---

## 一、前后端分离项目目录规划

```text
d:\PY\paiban\jianyi\
├── docs\                                # 工程与设计文档
│   ├── PRD_简忆JianYi_v1.0.md           # 产品需求文档（已完成）
│   └── API_SPEC_与项目目录规划_v1.0.md   # 本文档
├── submission\                          # 竞赛申报材料
│   ├── 初赛项目计划书_简忆JianYi.md
│   └── 初赛演示视频脚本与提交清单.md
├── core\                                # Python 核心算法与引擎层（P0 已完成并测通）
│   ├── models.py                        # 核心数据契约（EDL / Asset / Segment / Fact / Action）
│   ├── ai_client.py                     # OpenAI 兼容多模态客户端（VLM / ASR / Chat）
│   ├── media_probe.py                   # [B03-B05] 视频元数据、HSV 切分与三维画质体检
│   ├── narration_parser.py              # [B08] 口述语义结构化、叙事意图与事实核对卡抽取
│   ├── cross_modal_matcher.py           # [B09] 口述-镜头 N×M 跨模态匹配矩阵
│   ├── sequence_optimizer.py            # [B09/B10] Beam Search 全局序列优化与 EDL 生成
│   ├── edl_manager.py                   # [B10/B13] EDL 严格校验、差分微调与版本回滚管理器
│   ├── shot_planner.py                  # [P1] AI 拍摄策划与素材缺口检测
│   ├── renderer.py                      # [B11/B12] FFmpeg 确定性渲染与片段级哈希缓存
│   └── metrics_tracker.py               # [B14] 流量、耗时与缓存命中率统计
├── backend\                             # [B01/B02] FastAPI 统一 REST API 层（下一步新建）
│   ├── main.py                          # FastAPI 应用入口、CORS 配置与静态媒体挂载
│   ├── storage.py                       # 本地项目与版本快照持久化存储（data/projects/{id}/）
│   ├── schemas.py                       # Pydantic 请求/响应校验模型（自动生成 /docs Swagger）
│   └── routers\
│       ├── projects.py                  # 项目管理、AI 策划、缺口检测路由
│       ├── assets.py                    # 素材上传、分析、标签修改路由
│       ├── narration.py                 # 语音转写与口述结构化路由
│       ├── edl.py                       # 智能粗剪、事实核对、卡片/自然语言编辑、版本回滚路由
│       └── render.py                    # 视频渲染、导出下载与性能监控路由
├── frontend\                            # [A01-A09] React + TypeScript + Vite 前端工作台（下一步新建）
│   ├── package.json
│   └── src\
│       ├── api\client.ts                # 封装所有 FastAPI 请求
│       ├── types\edl.ts                 # 与后端 Pydantic 对齐的 TypeScript 类型定义
│       ├── pages\
│       │   ├── HomeDashboard.tsx        # 页面 1：首页创作工作台
│       │   ├── CreateProject.tsx        # 页面 2：项目创建页
│       │   ├── AssetManager.tsx         # 页面 3：素材管理页（左分类/中网格/右详情）
│       │   ├── NarrationStudio.tsx      # 页面 4：口述录入与理解页（左录入/中转写/右结构化）
│       │   ├── AiRoughCut.tsx           # 页面 5：AI 智能剪辑页（预览 + 镜头与匹配理由）
│       │   ├── EditWorkbench.tsx        # 页面 6：编辑控制页（卡片 + 核对卡 + 对话 + 版本）
│       │   └── ExportCenter.tsx         # 页面 7：视频导出页（720P/1080P、进度与下载）
│       └── components\                  # 公共组件（VideoPlayer、ShotCard、FactCard、DiffModal）
├── tests\                               # 自动化测试（核心引擎 + FastAPI 接口测试）
│   └── test_p0_pipeline.py
└── data\projects\                       # 运行时持久化目录（按 project_id 隔离，不入 Git）
```

---

## 二、统一 API 约定

- **基础前缀**：`/api/v1`
- **交互式文档**：FastAPI 启动后自动提供 Swagger UI（`http://localhost:8000/docs`）与 OpenAPI JSON（`http://localhost:8000/openapi.json`）。
- **统一响应信封**：
  ```json
  {
    "code": 0,
    "message": "ok",
    "data": { ... }
  }
  ```
- **错误规范**：非 0 `code` 或标准 HTTP 状态码（`400` 参数/EDL 校验失败、`404` 项目/版本不存在、`422` 请求体格式错误、`500` 渲染/内部异常），均返回清晰中文 `message`。
- **大模型配置传递**：通过全局设置接口或请求头/项目配置持久化（绝不将 API Key 写入源码或导出包）。

---

## 三、完整 FastAPI REST API 接口规范（共 21 个核心端点）

### 1. 项目与创作准备（对应页面 1、2 · 任务 B01/B02）

| 方法与路径 | 说明 | 请求体 / 参数 | 核心返回 `data` |
| :--- | :--- | :--- | :--- |
| `GET /api/v1/projects` | 获取所有项目列表与状态 | 可选 `?status=draft\|ready\|exported` | `[{project_id, title, theme, status, aspect_ratio, version, updated_at, cover_url}]` |
| `POST /api/v1/projects` | 创建新项目 | `{title, theme, aspect_ratio, target_duration_sec}` | 初始化的 `ProjectDetail` |
| `GET /api/v1/projects/{pid}` | 获取单个项目完整状态 | 路径 `pid` | `{project, assets_count, has_edl, latest_render_url}` |
| `DELETE /api/v1/projects/{pid}` | 删除项目及本地工作目录 | 路径 `pid` | `{deleted: true, freed_kb}` |
| `POST /api/v1/projects/{pid}/shot-plan` | [P1] 生成 AI 拍摄策划清单 | `{user_hint?: str}` | `{shot_plan: ShotPlanItem[]}` |
| `GET /api/v1/projects/{pid}/shot-gaps` | [P1] 素材缺口检测 | 路径 `pid` | `{suggestions: str[], covered_scales: str[]}` |

---

### 2. 素材管理与端侧/本地分析（对应页面 3 · 任务 B03–B06）

| 方法与路径 | 说明 | 请求体 / 参数 | 核心返回 `data` |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/projects/{pid}/assets/upload` | 批量上传手机视频/音频 | `multipart/form-data`: `files[]`, `kind=video\|audio\|bgm` | `{uploaded: MediaAsset[], failed: [{filename, reason}]}` |
| `POST /api/v1/projects/{pid}/assets/analyze` | 触发切分、三维体检与可选 VLM 标签 | `{enable_vlm: bool, sample_interval_sec?: float}` | `{assets: MediaAsset[], bandwidth_stats, elapsed_sec}` |
| `GET /api/v1/projects/{pid}/assets` | 查询素材列表 | 可选 `?filter=all\|low_quality\|selected` | `{assets: MediaAsset[]}` |
| `PATCH /api/v1/projects/{pid}/assets/{aid}` | 修改素材标签/景别/排除标记 | `{shot_scale?, visual_tags?, location_hint?, excluded?}` | 更新后的 `MediaAsset` |
| `GET /api/v1/media/{pid}/{rel_path}` | 预览原始视频、缩略图或成片 | 路径参数（支持 HTTP Range 拖动播放） | 二进制视频/图片流 |

---

### 3. 口述录入与语义理解（对应页面 4 · 任务 B07/B08）

| 方法与路径 | 说明 | 请求体 / 参数 | 核心返回 `data` |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/projects/{pid}/narration/transcribe` | 从视频原声或独立音频 ASR 转写 | `{asset_ids?: str[], audio_path?: str}` | `{transcripts: [{source_asset_id, text, ok, message}]}` |
| `POST /api/v1/projects/{pid}/narration/parse` | 口述语义结构化、叙事意图与事实抽取 | `{inputs: [{text, source_asset_id?}]}` | `{segments: NarrativeSegment[], fact_checks: FactCheckItem[], intent}` |

---

### 4. AI 智能剪辑与 EDL 生成（对应页面 5 · 任务 B09/B10）

| 方法与路径 | 说明 | 请求体 / 参数 | 核心返回 `data` |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/projects/{pid}/edl/generate` | 跨模态匹配 + 全局优化生成 EDL | `{target_duration_sec?, aspect_ratio?, mode?: "single"\|"multi"}` | `{edl: EDLProject, alternatives?: EDLProject[], validation_errors: []}` |
| `GET /api/v1/projects/{pid}/edl/current` | 获取当前版本 EDL、匹配理由与核对卡 | 路径 `pid` | `{edl: EDLProject, versions: int[]}` |

---

### 5. 编辑控制、事实核对与版本回滚（对应页面 6 · 任务 B10/B13）

| 方法与路径 | 说明 | 请求体 / 参数 | 核心返回 `data` |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/projects/{pid}/facts/{fid}/confirm` | 确认/修改事实核对卡并同步字幕 | `{new_value: str, confirmed: bool}` | `{edl: EDLProject, updated_clips: str[]}` |
| `POST /api/v1/projects/{pid}/edl/actions/parse` | 自然语言修改 → 解析待确认清单（不直接改） | `{instruction: str}` | `{proposed_actions: EditAction[]}` |
| `POST /api/v1/projects/{pid}/edl/actions/apply` | 确认执行卡片编辑或自然语言操作 | `{actions: EditAction[], instruction?: str}` | `{edl: EDLProject, applied: str[], warnings: str[]}` |
| `GET /api/v1/projects/{pid}/edl/versions` | 获取版本历史与两版本 Diff | 可选 `?from_v=1&to_v=2` | `{versions: int[], history: [...], diff?: {...}}` |
| `POST /api/v1/projects/{pid}/edl/rollback` | 无损回滚到指定历史版本 | `{target_version: int}` | `{edl: EDLProject}` |

---

### 6. 渲染导出、性能监控与系统设置（对应页面 7 · 任务 B11/B12/B14）

| 方法与路径 | 说明 | 请求体 / 参数 | 核心返回 `data` |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/projects/{pid}/render` | 执行 FFmpeg 增量缓存渲染 | `{resolution?: "720p"\|"1080p", keep_audio?: bool, use_bgm?: bool}` | `{video_url, version, render_elapsed_sec, cache_hits, clip_count, output_size_kb}` |
| `GET /api/v1/projects/{pid}/metrics` | 获取流量节省、各阶段耗时与缓存命中率 | 路径 `pid` | `{bandwidth_stats, stage_latencies_sec, clip_cache_hit_rate_percent, render_history}` |
| `POST /api/v1/settings/ai/test` | 测试大模型 API 连通性 | `{api_key, base_url, chat_model, vlm_model?, asr_model?}` | `{ok: bool, message: str}` |

---

## 四、7 页面 ↔ 接口 ↔ 纵向切片开发顺序对照表

| 开发阶段 | 纵向切片目标 | 前端页面（React） | 后端接口组（FastAPI） |
| :---: | :--- | :--- | :--- |
| **阶段 1** | 建项目、传视频、能预览 | 页面 1 首页工作台、页面 2 项目创建 | `projects` + `assets/upload` + `media` |
| **阶段 2** | 自动切分、画质体检、标签 | 页面 3 素材管理页（左/中/右三栏） | `assets/analyze` + `assets PATCH` |
| **阶段 3** | 录口述、ASR 转写、语义结构化 | 页面 4 口述理解页（三栏布局） | `narration/transcribe` + `narration/parse` |
| **阶段 4** | 口述匹配镜头、生成 EDL 预览 | 页面 5 AI 智能剪辑页（核心页） | `edl/generate` + `edl/current` |
| **阶段 5** | 卡片/核对/对话微调、回滚与导出 | 页面 6 编辑控制页 + 页面 7 导出页 | `facts` + `edl/actions/*` + `rollback` + `render` |
| **阶段 6** | 增量缓存、性能统计与联调压测 | 顶部性能看板抽屉 / 导出测试报告 | `metrics` + P1 缓存与防抖算法调优 |

---

## 五、确认后即可直接开工的第一步

确认这份接口规范与目录规划无误后，建议立刻按 **阶段 1 → 阶段 5** 的顺序快速落代码：
1. 先建 **`backend/`（FastAPI 完整接口层 + Swagger 文档 + 接口自动化测试）**，直接复用 `core/` 里已经测通的 P0 核心算法；
2. 再建 **`frontend/`（React + TypeScript + Vite 7 页面工作台）**，逐个页面对接 FastAPI 跑通真实视频端到端闭环。
