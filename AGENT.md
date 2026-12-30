# OpenMCU Lab 文档维护约定

本文件适用于 OpenMCU-Lab 项目。项目目前验证 STM32F103C8 裸机固件与 SHT45、AHT20、BME280 的交互，命令行、MCP 和本地实验台共用实验与判定逻辑。时钟配置为默认的 8 MHz HSI 和可选的 8 MHz HSE ×9（`--clock 72`）。

## 按变更更新文档（强制规则）

**每次更新或修改代码、参数、界面、MCP 工具、时钟/板级模型、测试或打包内容时，必须在同一次提交中同步修改文档，包括本地文档，不能只改代码。** 文档未同步的修改视为未完成。

本地文档指项目根目录的 [README.md](README.md)、包内操作手册 [openmcu/README.md](openmcu/README.md)，以及工作区上一级目录的产品计划 `../嵌入式验证平台产品计划.md`（本地文件，不在 Git 仓库内，修改产品范围或验收口径时同样要改）。改了 `openmcu/` 内行为时，`openmcu/README.md` 与根 `README.md` 都要核对；若两者内容受影响，须同时更新并用 `python tools/build_preview_zip.py` 重新生成 `../OpenMCU-Lab-preview.zip`（不要手工挑文件打 zip），保证体验包内的文档与源码一致。

| 改动 | 同步更新 |
|---|---|
| CLI 参数、JSON 输出、退出码、安装或启动方式 | 同时更新 [README](README.md) 和 [openmcu/README.md](openmcu/README.md) 的命令、示例和依赖说明 |
| MCU、外设、固件协议、场景字段、时钟或故障条件 | 同时更新根 README 与 openmcu/README.md 的支持范围、场景表和相关示例 |
| 网页或 MCP 的操作入口、参数和返回值 | 同时更新两份 README 对应操作流程，使用实际界面名称和工具名 |
| 验收结果或模型边界 | 更新相关报告的证据和范围说明，在根 README 链接经核对的报告 |
| 产品范围、阶段目标或验收口径 | 更新本地文件 [产品计划](../嵌入式验证平台产品计划.md)，保留原始计划和实际结果的区别 |

## 核对和发布

- 先从代码确认现行行为。CLI 以 `lab.py` 为准，场景以 `scenarios/` 和 `openmcu/scenarios.py` 为准，MCP 以 `openmcu/agent.py` 为准。
- 在同一次修改中更新受影响的文档。核对相对链接、命令参数和预期退出码。能安全复跑时执行文档中的关键命令，并记录实测范围。
- 周期固件观察使用 openmcu/signals.py 和 examples/periodic/signals.json。涉及采样窗口、状态码或变量时，同时检查 demo/periodic 的错误和正确固件。
- 板级配置检查使用 openmcu/wiring.py，时钟模型为 platform/LabF103Rcc.cs。修改任一项后，用 python lab.py qualify --wiring 和 python lab.py qualify --cube --wiring --clock 72 重跑两种时钟，再更新 demo/wiring 与 demo/clock72，并在 README 的时钟段落写明模型未模拟的内容。
- 时钟在报告与实验台页面中不是装饰字段：openmcu/report.py 传给 test_plan 的 clock_mhz、report.js 的 drawSetup 期望值（8 MHz：8/40/9；72 MHz：36/180/37）必须与 index 的 clock_mhz 一致。实验台 /run 接受可选 clock（8 或 72）；与源实验同时钟走 replay 复用 ELF，跨时钟由 studio.run_cross_clock 处理：内置版本走 firmware_choices 源码重建，variant 为 project/driver 且在 index["projects"] 有已核对源码快照的通过 project_from_snapshot / driver 快照重建（can_rebuild_clock 判定）；无源码的外部预编译 ELF、带 signals 的 SRAM 观察实验、retest 基线和换型仍拒绝网页跨时钟。
- judge.py 中通用 BOOT 文案与 evidence.json 其他字段会被 check_run 逐字重算比对，不能随意改写历史通用提示文案；新增时钟错配诊断只走新增的 CLOCK_PROFILE 分支或 stderr 提示。修改后必须对 demo/ 下所有 result.json 批次跑通 `python lab.py check`。
- 明确标注结果来自仿真、合成注入、串口回放或真机。缺少真机记录时保留“待实测”。区分通过次数与符合预期的缺陷对照次数。
- 模型与板卡扩展的文档纪律：产品计划「板卡与器件扩展的资产策略」记录了竞品核对与“下载上游模型 + 板级 profile”的扩展方案。STM32F4 尖刺已由 `python -m openmcu.f4_spike` 实测通过（6/6 对照符合预期，F4 参数在 `openmcu/profiles.py` 的 `stm32f407-spike`，板级检查走 `wiring.check_wiring(..., profile=...)`），但它只是独立实验入口，**未接入** `lab.py run/qualify`、网页或 MCP；`wiring.check_wiring` 不传 `profile` 时的 F103 快照键名与判定文案必须保持逐字兼容。资产下载锁 `tools/fetch_asset.py`、主链路通用 `mcu_profile` 抽象、外部仿真后端（Wokwi/LabWired 等）尚未实现——未实测前只能写为“计划/边界说明”，不得写成已支持型号或功能。修改 `f4_spike.py`、`profiles.py`、F4 分支或 `platform/stm32f4.repl` 后，须重跑 `python -m openmcu.f4_spike` 确认 6/6 符合预期。若未来引入上游模型或链接脚本资产：必须锁定精确 commit 与逐文件 SHA-256、剔除远端 `ApplySVD`、保留 LICENSE 文本并在报告中注明模型来源与版本；日常 run/check 不得联网拉模型；许可未明确允许再分发的文件（如部分厂商 SVD）只放本机 `.local` 缓存，不进 Git 仓库和 `OpenMCU-Lab-preview.zip`。
- 保留 `runs/` 中的原始证据。更新演示时从已核对的记录生成报告，分享前检查本机路径，并用 `python lab.py check demo/comparison` 复核随附示例。用 `python tools/export_demo.py <批次目录> demo/<名称>` 复制批次，该命令替换日志中的本机路径、更新对应摘要并重新判定。
- 更新体验包时核对其中的 README、代理约定、源码、上游许可证和演示版本，解压后检查相对链接及复现入口。用 python lab.py check demo/swap 和 python lab.py check demo/upstream 复算换型批次，后者含独立驱动的源文件和适配层摘要。
