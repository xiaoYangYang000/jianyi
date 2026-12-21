# 简忆（JianYi）· 口述驱动的 AI 随身拍摄与智能视频粗剪系统

采用 **方案 B（React Web 优先 + 统一 FastAPI 后端 + Python 核心引擎）** 前后端分离架构，后端 REST API 完全客户端无关，后续可无缝接入 Flutter Android 端。

---

## 一、项目目录结构

- `core/`：核心算法与确定性引擎层（镜头切分、三维画质体检、口述语义结构化、跨模态匹配、Beam Search 全局序列优化、EDL 校验/微调/回滚、FFmpeg 增量缓存渲染、性能统计）。
- `backend/`：统一 FastAPI REST 服务（21 个核心接口，启动后自动生成 `/docs` Swagger 文档）。
- `frontend/`：React + TypeScript + Vite 完整 7 页面工作台。
- `docs/`：`PRD_简忆JianYi_v1.0.md` 与 `API_SPEC_与项目目录规划_v1.0.md`。
- `submission/`：华南区域赛初赛项目计划书与演示视频脚本。
- `tests/`：核心引擎与 FastAPI 全生命周期自动化测试。

---

## 二、快速启动（前后端联调）

### 1. 启动 FastAPI 后端（端口 `8018`）
```powershell
cd d:\PY\paiban\jianyi
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8018 --reload
```
- Swagger 接口文档：`http://127.0.0.1:8018/docs`

### 2. 启动 React Web 前端工作台（端口 `5173`）
```powershell
cd d:\PY\paiban\jianyi\frontend
npm.cmd run dev
```
- 浏览器访问：`http://localhost:5173`

---

## 三、运行自动化测试
```powershell
cd d:\PY\paiban\jianyi
python tests/test_p0_pipeline.py
python tests/test_fastapi_e2e.py
```
