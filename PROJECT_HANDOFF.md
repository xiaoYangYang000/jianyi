# 简忆（JianYi）项目接力开发手册（PROJECT_HANDOFF）

> 换电脑后使用 Antigravity 打开本项目时，可先让它阅读本文件，10 秒即可完整衔接当前架构、测试命令与开发规范。

## 1. 项目定位与当前进度
- **作品名称**：简忆（JianYi）—— AI 导演副驾驶 × 一体化多轨视频剪辑工作台（全国大学生软件创新大赛·赛题三 AI + 影像）。
- **核心架构（端云协同五层）**：
  1. **前端工作台（`frontend/src/`）**：React + TypeScript + Vite。极简草稿箱启动页（4 套主题：云海蓝 / 陶土暖 / 鼠尾草 / 曜石夜；双路径新建：直接进剪辑台 / 生成 AI 拍摄建议）、全屏一体化多轨工作台（可收起父子树形导航、硬件时钟驱动 15Hz 节流监视器、多画中画自由拖拽缩放、独立跨镜多字幕轨、接缝转场点选、常驻右侧 AI 导演对话栏）。
  2. **REST API 后端（`backend/`）**：FastAPI（默认端口 `8018`，前缀 `/api/v1`），1MB 流式分块上传，`state_revision` 乐观锁。
  3. **四层 AI 导演副驾驶（`core/`）**：`context_builder.py`（10 维上下文）、`multimodal_index.py`（L1/L2/L3 分层索引）、`memory_manager.py`（项目记忆与长期个人偏好双层隔离）、`dependency_checker.py`（删改连带影响检查）、`copilot_engine.py`（意图编译、局部采纳、单项重生成）。
  4. **统一执行引擎与六大能力适配层**：`core/edl_manager.py`（21 种白名单 `EditAction` + 不可变版本快照栈）、`core/adapters/`（画面风格 `visual_style.opuscar`、手绘片头 `art_expression.anidoodle`、镜头配方 `shot_language.shotcraft`、动态花字 `motion_effect.vibemotion`、节奏卡点 `audio_rhythm.pdoom`、连贯体检 `smart_editing.onetake`；两阶段 0 额外 Token 路由）。
  5. **30fps 多轨渲染与质检门禁（`core/renderer.py`）**：FFmpeg 7.1（通过 `imageio_ffmpeg` 自动获取，不依赖系统 PATH）+ Pillow，2 倍超采样平滑运镜、`xfade`/`acrossfade` 接缝转场、多画中画叠加、`eof_action=repeat` 跨镜独立多字幕与 `motion_badge` 金蓝磨砂动态花字烧录、`<0.5s` 自动防黑屏质检。

## 2. 新电脑快速启动指南
1. 安装 **Python 3.9+** 与 **Node.js 18+**。
2. 安装 Python 依赖：
   ```powershell
   pip install -r requirements.txt
   ```
3. 安装前端依赖（或直接双击 `启动简忆.bat` 自动安装）：
   ```powershell
   cd frontend
   npm.cmd install
   ```
4. 启动与停止：
   - 双击根目录 `启动简忆.bat`（后端 `http://127.0.0.1:8018`，前端 `http://localhost:5173`）。
   - 双击根目录 `停止简忆.bat` 一键关闭前后端端口。
5. 配置大模型 API Key（可选，不配置也可使用内置离线确定性引擎）：
   - 启动后点击右上角 **「AI 接口」** 填入通义千问 / DeepSeek / OpenAI 等 API Key（仅保存在本地 `data/ai_settings.json`，已被 `.gitignore` 忽略）。

## 3. 全链路自动化测试命令（均应 100% 通过）
```powershell
python tests/test_stage1_copilot.py
python tests/test_stage2_ui_e2e.py
python tests/test_stage3_render.py
python tests/test_engine_extensions.py
python tests/test_6_adapters.py
python tests/test_multitrack_pip.py
python tests/test_multitrack_subtitles.py
python tests/test_fastapi_e2e.py
cd frontend; npm.cmd run build
```

## 4. 关键开发约束与避坑指南
- **语言与命名规范**：全程使用简体中文沟通；对外文档与界面直称 **「简忆」**，主题命名中不得出现“谷歌”字样；竞赛材料严格匿名（不得出现学校名、个人姓名或敏感地名）。
- **Python 3.9 兼容**：FastAPI / Pydantic 字段类型注解使用 `Optional[T]`，避免使用 Python 3.10+ 专属 `T | None` 语法。
- **Windows PowerShell 5.1**：命令行中不要使用 `&&` 或 `||`，使用 `;` 分隔；执行 npm 使用 `npm.cmd`。
- **FFmpeg 关键要点**：始终调用 `core.renderer.get_ffmpeg_executable()`；`xfade` 滤镜中 `setpts=PTS-STARTPTS` 必须位于 `fps=30,settb=AVTB` 之前；静态 PNG 独立字幕/花字 `overlay` 必须使用 `eof_action=repeat`。
