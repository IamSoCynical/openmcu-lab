# OpenMCU Lab 文档维护约定

本文件适用于 OpenMCU-Lab 项目。项目目前验证 STM32F103C8 裸机固件与 SHT45、AHT20、BME280、HS3001 的交互，命令行、MCP 和本地实验台共用实验与判定逻辑。时钟配置为默认的 8 MHz HSI 和可选的 8 MHz HSE ×9（`--clock 72`）。

## 按变更更新文档（强制规则）

**每次更新或修改代码、参数、界面、MCP 工具、时钟/板级模型、测试或打包内容时，必须在同一次提交中同步修改文档，包括本地文档，不能只改代码。** 文档未同步的修改视为未完成。

本地文档指项目根目录的 [README.md](README.md)、包内操作手册 [openmcu/README.md](openmcu/README.md)，以及工作区上一级目录的产品计划 `../嵌入式验证平台产品计划.md`（本地文件，不在 Git 仓库内，修改产品范围或验收口径时同样要改）。改了 `openmcu/` 内行为时，`openmcu/README.md` 与根 `README.md` 都要核对；若两者内容受影响，须同时更新并用 `python tools/build_preview_zip.py` 重新生成 `../OpenMCU-Lab-preview.zip`（不要手工挑文件打 zip），保证体验包内的文档与源码一致。

| 改动 | 同步更新 |
|---|---|
| CLI 参数、JSON 输出、退出码、安装或启动方式 | 同时更新 [README](README.md) 和 [openmcu/README.md](openmcu/README.md) 的命令、示例和依赖说明 |
| MCU、外设、固件协议、场景字段、时钟或故障条件 | 同时更新根 README 与 openmcu/README.md 的支持范围、场景表和相关示例 |
| 网页或 MCP 的操作入口、参数和返回值 | 同时更新两份 README 对应操作流程，使用实际界面名称和工具名 |
| 验收结果或模型边界 | 更新相关报告的证据和范围说明，在根 README 链接经核对的报告 |
| 产品范围、阶段目标或验收口径 | 更新本地文件 `../嵌入式验证平台产品计划.md`（工作区上一级目录，不在本仓库内），保留原始计划和实际结果的区别 |

## 核对和发布

- 先从代码确认现行行为。CLI 以 `lab.py` 为准，场景以 `scenarios/` 和 `openmcu/scenarios.py` 为准，MCP 以 `openmcu/agent.py` 为准。
- 在同一次修改中更新受影响的文档。核对相对链接、命令参数和预期退出码。能安全复跑时执行文档中的关键命令，并记录实测范围。
- 周期固件观察使用 openmcu/signals.py 和 examples/periodic/signals.json。涉及采样窗口、状态码或变量时，同时检查 demo/periodic 的错误和正确固件。
- 板级配置检查使用 openmcu/wiring.py，时钟模型为 platform/LabF103Rcc.cs。修改任一项后，用 python lab.py qualify --wiring 和 python lab.py qualify --cube --wiring --clock 72 重跑两种时钟，再更新 demo/wiring 与 demo/clock72，并在 README 的时钟段落写明模型未模拟的内容。
- 时钟在报告与实验台页面中不是装饰字段：openmcu/report.py 传给 test_plan 的 clock_mhz、report.js 的 drawSetup 期望值（8 MHz：8/40/9；72 MHz：36/180/37）必须与 index 的 clock_mhz 一致。实验台 /run 接受可选 clock（8 或 72）；与源实验同时钟走 replay 复用 ELF，跨时钟由 studio.run_cross_clock 处理：内置版本走 firmware_choices 源码重建，variant 为 project/driver 且在 index["projects"] 有已核对源码快照的通过 project_from_snapshot / driver 快照重建（can_rebuild_clock 判定）；无源码的外部预编译 ELF、带 signals 的 SRAM 观察实验、retest 基线和换型仍拒绝网页跨时钟。
- 实验台与报告前端不变量：`studio.parse_request` 返回 **7 元组** `(folder, steps, variants, config, rebuild, clock, mcu)`（改返回值必须同步 `test_wiring.py` 与 `test_studio_mcu.py` 及 `/run` 解包）；F4 请求忽略源批次 72 MHz 基线并将时钟归一化为 8（固定 16 MHz HSI），同 F4 走 `replay`、同 F103 保持原跨时钟/replay 分支、跨 MCU 必须走内置源码 `run_batch`（不可 replay 错架构 ELF）。顶栏 `openDocs` 按钮和 `docsDialog` 弹窗放在 `<dialog id="inputDialog">` **之前**，因为 `report.page(live=False)` 会裁掉 inputDialog 到 selection 之间的片段，放在那里才能保证离线报告也带 `docs`；新增按钮的 JS 绑定在 `report.js` 顶层、`openDocs`/`docsDialog` 必须在两种模式下都存在。改前端模板后可用 `python lab.py report demo/<批次>` 从已核对证据刷新静态 HTML（不影响 `check_run` 哈希）。
- judge.py 中通用 BOOT 文案与 evidence.json 其他字段会被 check_run 逐字重算比对，不能随意改写历史通用提示文案；新增时钟错配诊断只走新增的 CLOCK_PROFILE 分支或 stderr 提示。修改后必须对 demo/ 下所有 result.json 批次跑通 `python lab.py check`。
- 明确标注结果来自仿真、合成注入、串口回放或真机。缺少真机记录时保留“待实测”。区分通过次数与符合预期的缺陷对照次数。
- 模型与板卡扩展的文档纪律：产品计划「板卡与器件扩展的资产策略」记录扩展方案与实现状态。当前状态：(1) `tools/fetch_asset.py`（核心在 `openmcu/assets.py`）已实现带锁获取与离线 `verify`：默认缓存到本机 `.local/assets/<名称>/`（不进 Git 或体验 zip），自动拉取 `.repl` 的 `using` 依赖、注释远端 `ApplySVD` 并同时记录上游/落盘双 SHA-256，归档 LICENSE 并按 SPDX 标 `redistributable`；非白名单许可（`redistributable: false`）文件只能留在 `.local`。日常 `run`/`check`/`verify` 绝不联网；改 `assets.py` 后跑资产单测与 `verify` 实测缓存。(2) 板级 profile 已选择性接入主构建链：`lab.py run` 与 `lab.py qualify` 均支持 `--mcu stm32f407`（SHT45/AHT20/BME280/HS3001，固定 16 MHz HSI；`qualify --wiring` 用 4 个 F4 接线变体 `F4_WIRING_VARIANTS`，不含 `clock_values`），以及 `replay`（自动继承批次 `mcu_profile`）和 MCP `run_experiment` 可选 `mcu` 参数；随包新增已核对 F4 示例 `demo/f4-sht45`、`demo/f4-aht20`、`demo/f4-bme280`、`demo/f4-hs3001`（均由 `tools/export_demo.py` 导出，解压后 `build_preview_zip.py` 会对它们自动 `check`）。`--mcu` 不传时默认 F103，`result.json` 不加 `mcu_profile` 字段，`wiring.check_wiring` 不传 `profile` 时的 F103 快照键名与文案、`emulator.script` 默认输出、`report.js` drawSetup 的 F103 分支都必须保持逐字兼容。F4 的外部 `--project`/`--driver`/`--signals`/`--clock 72` 仍未支持；网页实验台「编辑场景」已支持 `--mcu` 下拉（仅内置变体跨 MCU 重建，走 `mode=test`，外部工程跨 MCU 与网页 `qualify` 仍未开放），文档不得写成已支持其他网页范围；BME280 没有 `skip_crc` 对照，变体表不得给它加该项以免误标 good 固件标签。修改 `profiles.py`、`f4_spike.py`、`platform/stm32f4.repl` 或 F4 profile 分支后，须重跑 `python -m openmcu.f4_spike` 确认 6/6 符合预期、实跑 F4 `run`/`qualify` 与 `check`，并在改动影响 F4 批次重算时重新用 `export_demo.py` 更新 `demo/f4-*`（不能手改历史 demo 目录后凑哈希）；修改主链公共代码还须跑全量单测和 `build_preview_zip.py`（覆盖全部 16 个 `demo` 的 `check`）。(3) HS3001 已按资产策略完成首次全链路扩展（2027-01-01）：`hs3001-upstream-model` 锁定上游 `Sensors/HS3001.cs`（commit `137582ff…`，MIT），是 `fetch_asset.py --repo` 真实 HTTP 路径的首次实测；运行时 `.repl` 声明必须写 `Sensors.HS3001`（写 `I2C.HS3001` 会让 Renode 1.17.1 平台加载卡死）。协议要点：测量请求是零字节写事务（`firmware/board.c` 的 `i2c_request`，改动运行时 I²C 时须同步 `firmware/cube/board.c` 的 HAL 版）、数据帧 4 字节大端无 CRC、湿度字节高 2 位是状态位（00 有效 / 01 陈旧）、14 位 RH+T 转换最慢 33.9 ms（`HS3001.wait_us=33900`，示例等待 35 ms）、`emulator` 全程 `I2CReadCount 4`（读突发必须恰好消费一个模型帧，否则控制器读队列跨事务残留字节）。判定侧：`judge_hs3001` 与 SHT45 同构（TX 形状 `TTRRRR`），`SAMPLE` 串口正则放宽为 8–16 位十六进制且 HS3001 允许 BUSY 状态行，`Step.raw` 4 字节帧按状态位给 OK/BUSY 预期（1x 状态拒绝录入）；`conversion.hs300_values/hs300_stimulus_matches` 复刻 Renode `HS3001.ConvertMeasurement` 的 14 位网格量化（含 C# decimal 的银行家舍入），修改换算时必须与该模型逐字节核对。随包示例 `demo/hs3001`（6 固件变体 + 5 接线变体 ×12 步，`export_demo.py` 导出、`check` 全过）与 `demo/f4-hs3001`（F4 上 6 固件变体 + 4 接线变体 ×12 步，全 MATCH）。F4 profile 的 `sensor_keys` 与 `F4_SENSOR_VARIANTS` 已包含 hs3001（无 `clock_values`，接线变体 4 个），修改任一后须重跑 `python -m openmcu.f4_spike` 确认 6/6 并实跑 F4 `qualify --sensor hs3001 --wiring`。
- 保留 `runs/` 中的原始证据。更新演示时从已核对的记录生成报告，分享前检查本机路径，并用 `python lab.py check demo/comparison` 复核随附示例。用 `python tools/export_demo.py <批次目录> demo/<名称>` 复制批次，该命令替换日志中的本机路径、更新对应摘要并重新判定。
- 更新体验包时核对其中的 README、代理约定、源码、上游许可证和演示版本，解压后检查相对链接及复现入口。用 python lab.py check demo/swap 和 python lab.py check demo/upstream 复算换型批次，后者含独立驱动的源文件和适配层摘要。
