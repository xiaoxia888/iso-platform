# SDD ledger — plan: docs/superpowers/plans/2026-11-16-numbering-and-native-cuts.md

Ruling: 用户明确要求立即实施，沿用已讨论的端口拓扑方案，无需再请求设计批准。
Ruling: 当前平台没有 Git 仓库，使用正式数据备份和隔离验证目录，不初始化 Git 或复制正式业务数据进行写操作。
Pre-flight: Task 1 的稳定 weld_id、source=split 和编号结果由 Task 2 消费；作业原模型保持不变，改写 IDF 引用必须映射回原模型。
Task 1: complete. 类型、分段计数正交；主管优先支持三通、四通、侧壁开口、嵌套、非焊接垫片连接，未知／闭环回退并提示。历史默认和手动编号均验证。1366×768 配置项一屏可见，浏览器保存和重开验证通过。
Ruling: 实际金陵三通与现有 parser 用例均证实 IDF 的 46 是离线支腿、47 返回主通道；已修正早期设计映射和合成用例。IDF 编码不等于模型 P-point 序号。
Ruling: 主／支管遍历需要跨过垫片，焊口识别的排除项不能直接复用于拓扑连通性。
Task 2: core complete; integration verification in progress. 已在真实 PDMS 用金陵管线 CS 0.5m 产生 3 个实体切管焊口，26 个焊口全部原生定位；临时验证目录由 %TEMP%/pdms-native-cuts-result.txt 指向。PLT/HIT/PDF/DXF/改写 IDF 均已生成。
Verification: 首次完整后端 121 tests OK；新增边界、零长度端口、单位／原点用例后局部 21 tests OK。前端构建通过，新增浏览器配置测试通过。完整后端和浏览器组合矩阵待最终版本重跑。

Review fix pass: 复核重现并修复原生字体选择、导入管内切点遗漏、反向管段端点元数据错属、同引用交界处计划切点遗漏、原生局部引用导致缓存失效；均先 RED 再 GREEN。共享分支识别用于 seton 的定位上下文和重合检查。无可靠母管端口上下文的根部明确提示复核。审查确认无剩余 Critical/Important 问题。
Native verification: 将实际 001 管线的一个支管台构造成合法 45/46/47 TESO 测试，23 个焊口全部定位，根部与支管端无重合。额外实际 002 管线初次暴露普通三通回程口 47 的定位记录上下文错误；新增回归并改用相邻元件上下文后，42 个焊口全部定位，无未定位／重合。零长度且未建模的离线支口按根部叶节点处理，002 的主管优先不再回退。
Task 2: complete. 单 IDF、导入切点、两端点和反向片段、单位／原点、规范覆盖、原生输出及配套重放验证已覆盖。
Task 3: final verification/deployment in progress. 初次浏览器全套 19 passed，原生 PDMS 字体回归导致一项失败；修复后该单项真实引擎测试通过，完整最终套件待重跑。

Final verification: 后端完整 136 tests OK（73.652s），浏览器完整 21 tests passed（3.2m），含 12 种编号组合的原生 PDF 文本核对；前端最终构建成功。验证结果及 PDF、改写 IDF、原生配套包、截图保存在 output/verification-numbering-cuts-20261116/。
Delivery: 新构建已安装到 frontend/dist。正式数据库 24 个 jobs、1517 个 entities 的逐行 payload 哈希与部署前备份一致，未修改正式项目、材质或任务。
Ruling: 自动审批拦截了停止 PID 32628（现有 backend/run.py 服务）的操作，工具未给出详细原因；该命令未执行。没有换工具终止该进程，也没有额外启动使用同一数据库的第二个服务。代码与构建就绪，用户关闭旧启动窗口并重启 start.cmd 后生效。当前运行后端仍为旧进程，不声称服务已升级。
Task 3: code, review, build and verification complete; service restart requires the user due to automatic approval rejection.
