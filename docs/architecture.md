# IDF 两条路径与统一焊口表

## 数据流

```mermaid
flowchart TD
    A[IDF + PLT + HIT] --> D[配套与引用校验]
    B[原生 ASCII IDF] --> C[独立 PDMS 适配器]
    C --> D
    D --> E[统一模型：毫米坐标、管件、端口、材料、原生引用]
    E --> F[拓扑编号，分段需显式执行]
    F --> G[分类接口与人工修订]
    G --> H[有版本的焊口表]
    H --> I[IDF + HIT + 原生 PLT 几何定位]
    I --> J[排布、PDF、复核清单、审计包]
```

源文件不可变。`weld_id` 由管线身份、物理坐标和焊接类型生成，与显示编号分离；改变编号前后缀不会改变分类结果关联。同一坐标的 BW 与 OLET 分别保留。旧任务在匹配类型相同时保留原 ID，旧 HIT 引用通过唯一的旧 ID 回退。任务保存原始文件 SHA-256、项目配置快照、全局材质库版本、焊口表版本和出图数据哈希。

## 模块职责

| 模块 | 职责 |
| --- | --- |
| `parsers/idf.py` | 固定宽度 140 选项、续行、原点、口径单位、交错分支延续、元件引用 |
| `parsers/plt.py` | 严格解码原生笔画，保留图幅，遇未知指令停止 |
| `parsers/hit.py` | 页内定位索引，引用不限定为数据库数字格式 |
| `services/bundles.py` | 分页排序、同名 PLT/HIT 配对、页内坐标范围检查 |
| `services/welds.py` | 接口与原生焊口、CS/SS 分段、自然编号、后缀 |
| `services/numbering.py` | 类型三种计数模式、分段两端号／流水号、手改编号与重号校验 |
| `services/task_inputs.py` | 多文件／文件夹上传、相对路径保留、批量配套归属和输入校验 |
| `services/workspace_scope.py` | SITE／ZONE／多选管线的统一范围、SQL 分页和增量健康状态 |
| `services/workspace_operations.py` | 跨导入批次的范围队列、逐条进度、部分失败及结果合并 |
| `services/segmentation.py` | 显式分段、最新材质和规则快照、失败保留旧表及元件错误 |
| `services/material_errors.py` | 合并相同材料问题并提供六列 CSV 数据 |
| `services/import_progress.py` | 实际上传后处理进度、重启恢复未完成导入 |
| `services/tasks.py` | 出图批次、重复解析／生成、范围选择、进度、任务分页和删除恢复 |
| `services/job_execution.py` | 共用的 PDMS 底图准备和单管线交付，自动补齐所需底图 |
| `services/task_exports.py` | 当前有效管线结果合并、PDF 管线书签、批次 CSV／摘要／ZIP |
| `services/projects.py` | 项目模板／规则、乐观锁、历史快照迁移 |
| `domain/materials.py` | 有时限的正则与术语匹配、原生关联优先级、冲突判定 |
| `services/materials.py` | 全局牌号、CS／SS、原生目录关联、口径规格、库版本 |
| `services/material_transfer.py` | 全量校验和材质库跨机器迁移 |
| `engines/catalogue.py` | PARAGON 读取 SMTE、SPCO→MATXT，导出可归档 XML |
| `engines/batch.py` | 出图与目录同步共用的脱敏日志、批处理和进程树管理 |
| `services/weld_imports.py` | 旧表解析、预览、管线／类型／坐标核对、项目表与编号保留 |
| `services/weld_details.py` | 双侧元件归属、材质／规格／数量／坐标补全 |
| `domain/weld_table.py` | 前端与 CSV 共用的焊口表字段映射 |
| `services/classification.py` | 分类算法协议；默认实现不猜测分类 |
| `services/locating.py` | 元件、原生焊口图元、控制点证据及同页管轴插值 |
| `rendering/` | 字体实际宽度、编号框排布、矢量底图、输出和文字回查 |
| `engines/` | 原始传输文件资源重定向、PDMS 调用、超时和进程树隔离 |
| `services/jobs.py` | 任务状态、队列、版本、编辑冲突、产物失效与发布 |
| `services/storage.py` | 本地 SQLite 与任务目录 |
| `services/paging.py` | 管理列表共用的 SQL 筛选、COUNT、LIMIT／OFFSET、页码边界 |
| `services/native_materials.py` | 原生目录分页查询、来源范围和识别原因，返回当前页元数据 |

默认「保留来源布局」的原生 PDMS IDF 流程保留 140 个绘图选项和几何记录，替换输出、符号和字体资源路径。引擎进程串行运行，使用独立临时工作目录；本项目不复制、不导入旧项目代码。

前端不按处理阶段锁定操作。「解析 IDF」重建焊口表并保留稳定 ID 对应的人工编号、分类和定位；「生成图纸」读取当前焊口表，按需调用 PDMS，然后出图。原生定位点集合不变时，单纯更换编号模式复用已有底图；分段点或模板改变时自动重建底图。

配套导入从原始 PLT／HIT 生成交付副本，并沿用原安装尺寸和图页。IDF 分段结果为每段直管提供件号、口径和按毫米取整的净长。图面使用 `L=` 净长标注，切管表复用原表栏位和间距，两者共用这批管段数据。原件号通过纸面位置和原表对应确认，新管段续用整数件号。出图复用原 PLT 的对接焊口和数字字形，HIT 追加切管焊口引用，配套 PDF 使用同一组局部更新。对应关系无法核对时记录切管复核原因。

PDMS 同步使用工程出图配置对整线执行 `DETAIL PIPE`。平台核对引擎诊断和出图完成标记后，只保存 IDF 与出图配置。工作台出图时使用本次同步的配置处理 IDF，并由 ISODRAFT 生成图页及定位记录。

`POST /api/tasks` 一次上传一个批次，后端为每条管线维护独立 `jobs` 记录，`task_id` 关联批次。`POST /api/tasks/{id}/parse` 与 `/draw` 接收 revision，可选 job_ids 限定当前管线；不传则操作全部。单条管线失败后继续处理其余管线，合并结果只使用本轮有效图纸。`GET /api/tasks` 按创建时间倒序做 SQL 分页，`DELETE /api/tasks/{id}` 和 `POST .../restore` 负责逻辑删除和恢复。

`domain/templates.py` 提供独立于焊口规则的模板目录；`engines/templates.py` 在工作副本中应用平台自带的标准公制配置。通用 A2/A3 启用原生图框和材料栏，移除来源项目的 3 类纸面文字定位记录，由 PDMS 重新分页；保留来源口径单位、投影方向和字体模式，几何和原始 IDF 不变。配置基于本机 PDMS 12.1 SP4 的原生 CHECK 导出校验，运行时不调用旧项目模块。

A3 的原生底栏容不下完整符号图例和管段编号解释，因此按原生命令 `ATEXT 410 ''` 的对应 IDF 表示关闭该解释，保留符号图例。空文本记录放在管线名之前、版本与资源头之后，顺序通过实际 PDMS 读取验证。

`PUT /api/jobs/{job_id}/template` 接收 `revision` 和 `template_id`（`source` / `standard-a2` / `standard-a3`）。模板切换仅适用于单 IDF 还原，清除旧配套图页、人工纸面定位和当前产物，保留稳定焊口 ID 对应的分类。模板身份、版本及有效原生选项进入审计和快照；配套模式可以重新读取这些生成文件，不能直接为已有 PLT/HIT 重新排版。

前端模板和规则在「出图配置」中维护，项目通过 profile_id 绑定复用配置；旧任务级接口为兼容保留。`PUT /api/jobs/{id}/project` 显式应用配置快照，再次解析也应用有效项目的最新配置。已有管线不会随配置保存而静默改图，版面变化清除旧人工纸面位置。

`DELETE /api/projects/{id}` 校验 revision，并永久删除项目、目录、管线、源文件、结果、导入和同步记录；运行中不可删除。共用配置及全局材质库保留，不提供项目恢复入口。存储职责见 [storage.md](storage.md)。

全局材质存储在 SQLite `entities` 表，以 `material`、`native-material`、`dimension` 区分实体，均无 project_id。原生目录按「目录名称＋原生名称」合并；人工关联与原生字段分开存储，原生描述变化触发复核。普通解析／出图保留冻结的分段点，不要求所有直管材质已分类。通过 `POST /api/workspace/operations` 提交 action=segment 时，统一获取最新材质和分段规则快照；一条管线的材质错误只阻止该管线更新分段，不影响其他管线或旧表。再次执行会自动获取最新库，无需独立刷新按钮。同批运行期间库变化不改变该批快照。

工作台所有批量操作及导出共用 Scope（project/site/zone/pipelines）。选择在提交时固定，运行期间锁定相应管线，执行结果不改变管线所属批次。范围列表在 SQL 中筛选、计数和分页，健康状态单独增量查询；结构树仅在目录或管线增删时重新加载。材质问题按管线、代码、描述和原因合并，导出仅一个工作簿、一张六列表。

管理查询支持 `GET /api/projects?page=1&limit=10&search=...&status=all`、`GET /api/materials?page=1&limit=10&search=...` 和 `GET /api/materials/dimensions?page=1&limit=10&search=...`。项目和标准材质不传 page 时保留原有完整列表契约，供项目选择器、关联选择器使用。

`GET /api/materials/native` 在 SQLite 中筛选、排序并分页，使用 `json_remove` 不向列表传输大量关联编码；详情接口只返回少量编码示例。scope 为 all／piping／other，管道来源只按已知 `PDMSPIPE` 目录命名筛选，不修改、忽略或删除任何记录。state 支持全部、需完善／复核、已关联、已排除。`POST /api/materials/native/{id}/material` 从原生描述创建标准材质，建立明确关联并对相同术语重新匹配。

前端 `PageControls` 和 `use-page-query` 统一分页、每页条数、取消过期请求和查询状态。项目列表与 `ProjectEditor` 配置弹窗分离；弹窗按基本信息、模板、焊口规则拆分，并固定底部保存操作。列表容器限制在视口内，表格内部滚动，分页栏保留在可见区域。

焊口表导入作为当前管线的可选回填，预览记录原表行号、管线分布、校验结果和任务版本，再通过预览 ID 显式应用。旧项目表映射仅归档，新任务不自动选用。导入编号不参与自动前后缀生成，页码由本次 HIT／定位结果确定。重新解析保留后续手改编号和分类；清空手改编号恢复原导入编号。原始 CSV 和逐行原始字段分别保存在磁盘和导入实体，内部 ID 无需暴露为必填 CSV 列。

E3D 转换由 `engines/e3d.py` 独立负责：几何、口径单位及版面记录保持不变，工作副本适配为 PDMS 12.1 读取格式，选项 71/74/79 分别启用 PDF/HIT/TrueType。根据当前规则重新提取焊口，再添加 `WELD_<weld_id>` 原生定位记录；已有失败任务重试也会重新提取，避免沿用旧解析结果。

`engines/weld_locators.py` 的 `port-context-v2` 协议按接头端口选择原生定位上下文：支管台根部关联到相邻母管，支管端关联到支管台。PDMS 12.1 将同一个支管台上下文中的根部、承插端 149／-73 记录压到同一 HIT 位置，因此不能只按“支管台优先”分配两端。原始坐标、焊口 ID 和编号保持不变，审计保存每个定位点的所属元件与原始行号。

旧版配套文件若把同一支管台两端映射到同一纸面位置，定位器保留支管端，根部保持待定位并给出原因。IDF 模式生成图纸时自动更新旧原生定位，配套文件可重新校验并人工核定根部。明确的手工定位保留。该检查允许相同三维节点、不同焊接类型的真实共点接头，不因类型不同强行挪动位置。

`engines/e3d.py` 的 `word-v2` 中文保护协议以连续词为单位保护中文、混合数字和字面量 `&`，根据字宽预留原生排版空间，不添加原文中不存在的空格。`engines/localized_text.py` 依据原生 PDF 字符位置整词恢复文字，统一该词字号，并与 DXF 替换数量核对；标识被原生引擎截断时明确失败。TrueType PLT 的文字位于配套 PDF；`rendering/native_pdf.py` 逐页按几何拟合 PDF 和 PLT 的纸面平移量，保留矢量底图和中文字体，并把原图文字区域纳入标注避让。整份原始 PDF 可以按页读取，交付包中的 PDF 为整条管线的标注成图。

## 坐标和定位

- 模型内部使用毫米，IDF 几何记录的百分之一毫米与 300 记录的米制原点分别换算。
- PLT/HIT 使用纸面毫米，原点位于左下；PDF/SVG 渲染时统一转换到左上。
- HIT 表示元件关联位置，不直接等同于焊口。通过原生符号、端口方向及多个独立元件约束定位。
- HIT 与 PLT 的小范围平移由同页多个独立控制点拟合，不采用项目固定的 0.9 mm 偏移。
- 图页或候选点不唯一时保留歧义。人工定位显式记录为 `manual`。管内新增切点记录为 `inferred`，保留复核说明。
- E3D 还原优先读取 `WELD_<weld_id>` 的原生 HIT 位置，避免用等比例投影推算非等比例图纸。相同引用落在不同图页时保持歧义；配套文件中也能识别这一稳定引用协议。

## 分类算法接口

Python 扩展点为 `WeldClassifier.classify(pipeline, welds) -> dict[weld_id, classification]`。当前默认 `PendingClassifier` 返回空映射，焊口保持 `unknown`。

外部算法也可批量回写：

```http
PUT /api/jobs/{job_id}/classifications
Content-Type: application/json
```

```json
{
  "revision": 1,
  "version": "my-prefab-algorithm-v1",
  "mapping": {
    "真实的weld_id": "shop",
    "另一个真实的weld_id": "field"
  }
}
```

可用分类为 `unknown`、`shop`、`field`。未知焊口 ID 或过期版本会整体拒绝；不会部分写入。成功后追加配置后缀、更新版本，并使旧产物失效。此接口本身不包含分类算法。

## 出图一致性

只对当前焊口表版本生成图纸。输出后逐页回查 PDF 实际文本与本页标注编号；不一致时不发布该结果。出图 ZIP 含输入文件、CSV/JSON 焊口表、快照、定位/排布结果和问题清单，便于在其他机器复现配套模式。

`review` 表示已有图纸且仍有事项需复核；`failed` 表示当前操作未通过，不能把进程退出码或文件存在当作成功。后端重启会将运行中任务标记中断，由用户确认后重试。
