# Numbering and Native Cuts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** 实施项目级主管优先编号，并将分段焊口作为实体写入出图 IDF。

**Architecture:** 独立端口拓扑排序服务接在既有识别和计数之间；独立 IDF 改写服务生成原生出图输入并记录引用映射。作业保留原始模型及人工编辑，生成和导出复用同一改写结果。

**Tech Stack:** Python/FastAPI/Pydantic/SQLite，React/shadcn，unittest/Playwright，PDMS 12.1。

**Spec:** ../specs/2026-11-16-numbering-and-native-cuts.md

## Global Constraints

- 默认顺序兼容；手动编号、分类、定位保留；不调用旧平台代码。
- 不修改上传原件，不向业务界面暴露引擎实现细节，不修改 PDMS/EP3D 安装。
- 原生引擎验证使用隔离数据和串行任务，不写正式项目配置。

## Review Focus

- IDF 延续记录跨支路交错，不能按出现位置当端口序号。
- 同径三通、斜三通、管壁中间开口，以及支管再次分叉。
- 分段减少／增加后旧原生缓存，且手改号码不能重置。
- 导出重放时切管实体、坐标和引用都能对应。
- 配套文件模式无需凭空调用引擎，界面清楚区分原生实体与沿用布局。

### Task 1: 端口语义与编号顺序
- [ ] 新增 `test_numbering_order.py`，先运行观察失败。
- [ ] 扩展模型端口语义、`WeldRules.numbering_order`，实现独立 `services/numbering_order.py`，接入 build_welds。
- [ ] 在项目规则 UI 加选择；验证历史配置和各种计数／分段组合及手改保留。

### Task 2: 原生分段 IDF
- [ ] 新增 `test_native_cuts.py`，验证实体切管、长度、单位、边界和元数据，先观察失败。
- [ ] 实现 `engines/pipe_cuts.py`；接入 prepare_transfer、作业缓存和导出包。
- [ ] 用实际 PDMS 生成 PLT/HIT/PDF/DXF，确认每个切管点有独立原生定位并可重放。

### Task 3: 全链路验证与交付
- [ ] 后端全套、前端构建、浏览器配置／手改／实际图纸与导出验证。
- [ ] 新鲜复核完整改动，处理重要问题并验证。
- [ ] 备份正式数据和代码，安全更新当前本机服务，核对既有数据完整。
