# 数据库与配置文件的边界

平台使用 **SQLite**，数据库为 `data/jobs.sqlite`。前端通过后端 API 读写业务数据，浏览器只保存上次选中的项目，不把业务记录保存在本地缓存中。

| 数据 | 存放位置 | 原因 |
| --- | --- | --- |
| 项目、启用状态、配置绑定和版本 | SQLite `entities`，kind=`project` | 可编辑、可分页查询；项目删除直接移除记录与所属业务数据 |
| 可复用的模板、焊口规则与元件参数 | `entities`，kind=`drawing-profile`；项目保存 `profile_id` | 多个项目共用一套配置，管线保存所用配置版本和快照 |
| 上传的 PDMS 出图选项文件 | `data/pdms-templates/` 中按模板 ID 保存的 `.met` 或 `.imp`，文件名和绑定记录在 SQLite | 同名上传替换该模板文件，已有出图配置继续引用原模板 ID。旧版模板在启动时迁入此目录 |
| SITE、ZONE、项目的 PDMS 来源绑定 | `entities` 中的 `drawing-site`、`drawing-zone` 及 project 的 `pdms_source` | 保存项目结构和原生工程/MDB/用户/原生选项文件；同步管线另存原生引用、来源路径和三文件校验值 |
| SITE／ZONE 目录及归属 | `entities`，kind=`drawing-site`／`drawing-zone` | 按项目维护，树只在结构变化后查询 |
| PDMS 连接标识、工程、MDB、用户和管线原生引用 | 项目的 `pdms_source` 与管线的 `source_origin` | 保留同步时的工程身份和出图配置。出图时从本机连接读取凭据 |
| 标准材质、CS／SS、术语、正则、明确材料编码 | `entities`，kind=`material` | 全平台共用、可查询编辑，带版本控制 |
| PDMS 原生材料文本、目录关联、人工关联与复核状态 | `entities`，kind=`native-material` | 全局字典；重复同步保留人工关联 |
| DN、英制和外径参考值 | `entities`，kind=`dimension` | 用户维护的结构化规格数据 |
| 焊口表导入预览、校验行、原始字段 | `entities`，kind=`weld-import`，任务记录保存选用的导入 ID | 可选的任务级回填，支持行级校验和任务版本验证，不作为新任务的前置条件 |
| 旧版项目与管线的导入映射 | `entities`，kind=`project-weld-table` | 仅保留历史归档，新任务和应用项目配置不再自动选用这些映射 |
| 出图批次、名称、管线关联、创建时间、运行进度、删除状态、合并结果 | `entities`，kind=`drawing-task` | 内部批量执行单元，支持一次导入多条管线；前端不再维护独立任务历史 |
| 当前树范围操作、固定管线选择、进度、结果和版本 | `entities`，kind=`workspace-operation`；文件在 `data/workspace-operations/` | SITE／ZONE／多选管线共用执行服务，不改变原管线归属；每个项目仅保留最近操作记录 |
| 分段快照、材料库版本、失败元件信息 | `jobs` 内的 `segmentation` | 分段独立运行，失败保留旧焊口表；清单按范围汇总为单工作表 Excel |
| 上传、校验和入库进度 | `entities`，kind=`import-progress` | 独立查询实际进度；重启后清理尚未发布的新管线，保留原有数据 |
| 节点表格导入预览、目标版本及原始文件 | `entities`，kind=`workspace-table-import`；`data/workspace-table-imports/` | 预览固定匹配对象，确认时校验版本；全部校验通过后统一发布，未出现在表中的管线不改动 |
| 当前导入清单和元件表覆盖范围 | `jobs` 中 `imported_rows`／`weld_table_authoritative`／`component_table_overrides` | 重新解析或出图继续以导入行清单为准，按对象身份匹配导入行 |
| 管线、焊口清单、手改编号、预制／安装分类、人工定位、运行状态、单管线结果索引 | SQLite `jobs`，`task_id` 指向所属批次 | 每条管线独立版本和出图状态，图纸与焊口表共用同一管线版本 |
| 材质库版本、导入版本、同步状态、迁移标记 | `entities`，kind=`meta` | 控制业务版本与后台任务状态 |
| 本机 PDMS 路径、引擎选项和已保存的连接 | `data/settings.json` | 连接按各自的工程、MDB 和用户保存，默认连接单独设置 |
| PDMS 密码 | `settings.json` 中每条连接的 Windows DPAPI 加密数据 | 换机器或 Windows 用户后重新输入。旧配置仍支持 `PDMS_PASSWORD` |
| 固定图框的 140 项引擎参数 | `backend/app/engines/profiles/standard-metric.json` | 随平台版本发布的固定引擎配置；项目使用哪个模板仍存数据库 |
| `config/*.example.json` | 示例配置文件 | 供命令行和部署参考，页面维护的实际规则以数据库为准 |
| 原始 IDF、PLT、HIT、PDF、导入 CSV | `data/jobs/`、`data/weld-imports/` | 保留原始文件，数据库保存业务关联与 SHA-256 |
| 批量导入结果及逐条失败原因 | `entities`，kind=`task-import`；`data/task-imports/<id>/failures.csv` | 成功与失败独立统计，失败管线不覆盖已有数据，可下载清单 |
| 管线源文件组及原名对应关系 | 管线的 `source_files`；`data/jobs/<id>/uploads/` | 集中保存 IDF 与所有页 PLT/HIT/PDF，内部配对改名保留原始路径与摘要，下载组使用原名 |
| 批量上传的相对路径与文件摘要、合并交付包 | `data/tasks/<task_id>/` | 目录层级用于配套文件归属；上传完成后保留清单和各管线原始文件，成功生成后只保留当前合并结果 |
| 生成的 PDF、SVG、PLT/HIT、DXF、ZIP、引擎日志 | 对应任务的磁盘目录 | 大文件适合文件系统；数据库记录路径、版本、摘要和结果，不塞入数据库 BLOB |

主体业务记录使用 `jobs` 与按 kind 区分的 `entities`，内容使用 JSON；标注对象与汇总另有索引表。项目、范围管线、原生目录和规格查询在 SQL 中执行筛选、统计与 LIMIT／OFFSET。项目、批次关联和项目更新时间有数据库索引；范围列表仅投影名称、状态、归属等必要字段，树状态通过增量查询更新，不传完整焊口表或重新加载目录。字段可随平台演进，后续多用户服务可再按实体拆为独立关系表。

## 当前管线、覆盖和删除

管线归属为项目 → SITE → ZONE。覆盖键为项目 ID、ZONE ID 和不区分英文大小写的管线号。新输入通过解析及配套文件校验后发布，继承能够匹配的人工修改，删除旧管线数据库记录、标注索引及其磁盘目录；空的旧批次一并删除，仍有其他管线的批次保留但作废旧合并结果。不同项目或 ZONE 的同名管线互不覆盖。

管线删除验证 revision，并检查管线及所属批次是否空闲。数据库通过外键级联清理标注对象与汇总索引。成功重新出图会清理该管线和批次的旧输出，不积累运行版本；旧版兼容 API 仍保留批次删除与恢复入口，界面不再展示任务历史。升级不自动批量清除已有管线，重新导入同名管线时才执行替换。

## 项目永久删除

删除验证 revision，并检查管线、批次和 PDMS 同步均未运行。数据库直接删除项目、SITE/ZONE、所属管线与批次、导入焊口表和批量导入结果、同步状态以及旧映射；标注索引随管线外键级联删除。

随后清理项目拥有的源文件、图纸结果、导入文件与同步日志目录；所有文件目标必须在对应工作目录内。没有已删除项目列表或恢复 API。共用出图配置、全局标准材质、PDMS 材料目录和规格库、引擎设置不会随项目删除。

过期删除返回 409。删除默认项目后，重启服务不会自动重建；用户可自行新建项目。备份 SQLite 应使用 SQLite backup API，并同时备份 `data/` 中的文件目录；只复制数据库不能带走对应图纸文件。密码需按迁移机器的 Windows 用户重新配置。
