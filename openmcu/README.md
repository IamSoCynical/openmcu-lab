# OpenMCU Lab 操作手册（openmcu 包内指南）

本手册放在 `openmcu/` 包内，方便在查看或修改 Python 源码时直接查阅。所有命令默认在**项目根目录**（含 `lab.py` 的目录）执行。更完整的演示报告索引见根目录 [README](../README.md)，改动代码时的文档同步要求见 [AGENT.md](../AGENT.md)。

## 1. 环境与依赖自检

- 必需：Python 3.10+（仅看 HTML 报告只需浏览器）、Renode 1.17.1（仿真）、ARM GCC（`arm-none-eabi-gcc`，编译新驱动时需要）。
- Renode 可放入 `.local/renode_1.17.1-portable/renode.exe` 或设置环境变量 `RENODE`；ARM GCC 加入 `PATH` 或设置 `ARM_GCC`。
- 可选：STM32CubeF1（`--cube`，设 `STM32CUBE_F1`）、Python 包 `mcp>=2.3,<3`（仅 `mcp` 命令，`pip install -r requirements-mcp.txt`）、`pyserial>=3.5,<4`（仅实物串口采集，`pip install -r requirements-uart.txt`）。

`python lab.py doctor` 逐项列出必需/可选工具状态；缺 Renode 或 ARM GCC 时直接给出下载 URL、SHA-256、推荐解压路径和环境变量设法，必需工具齐备退出 0、否则退出 2。脚本可用 `python lab.py doctor --json` 取结构化结果。

```powershell
python lab.py doctor
python -W error::DeprecationWarning -m unittest discover -s tests   # 74 项
python lab.py check demo/comparison
python lab.py check demo/swap
```

需要重打随包体验 zip 时，在项目根目录执行 `python tools/build_preview_zip.py`（自动脱敏检查、相对链接检查、解压跑单测与 demo `check`）。

## 2. 三条使用入口

### 2.1 本地实验台（网页）

```powershell
# 双击 OpenMCU-Lab.cmd，或：
python lab.py studio --open
python lab.py studio demo/clock72 --open          # 直接打开 72 MHz 对照批次
python lab.py studio --project examples/aht20 --open   # 接入自己的工程目录
```

- 网页只绑定本机回环地址。关闭启动窗口或按 `Ctrl+C` 停止。
- 「编辑场景」可改温湿度输入、导入/导出 JSON、选择时钟（8 MHz · HSI 或 72 MHz · HSE ×9）并重新运行。
- 「编辑场景」还提供 **板卡 MCU 下拉框**（`stm32f103` / `stm32f407`）：选 F4 自动锁定固定 16 MHz HSI；同 MCU 不改时钟走 replay，跨 MCU 用目标板内置源码重建（限内置变体，外部工程/外部 ELF/SRAM 周期/换型跨 MCU 返回 400）。页面顶栏有 **docs · 怎么做** 按钮打开内置使用指南（离线 HTML 报告同样可用），顶部导航含三个 `demo/f4-*` 示例。
- 网页切换时钟支持内置版本及带已核对源码快照（`projects` 记录）的接入驱动/自选解码器从源码重建；无源码的外部预编译 ELF、SRAM 周期观察固件和换型实验跨时钟须改用 CLI `--clock`。
- 改同一工程代码时，把目录拖到 `OpenMCU-Lab.cmd` 启动，或加 `--project`；源文件变动后需重新「检查输入」再运行或复测。
- 新实验写入 `runs/studio/`；本机对照批次来自 CLI `qualify` 输出目录。

### 2.2 命令行（CLI）

通用退出码：`0` 通过/符合预期；`1` 存在失败或确定冲突；`2` 证据不足、输入无效或环境受阻（BLOCKED）。

| 任务 | 命令示例 | 说明 |
|---|---|---|
| 跑单个固件 | `python lab.py run --variant swapped --json` | 默认寄存器参考版；`swapped` 预期退出 1 |
| 对照验证测试台 | `python lab.py qualify --rounds 10 --jobs 6` | 故意缺陷被检出算符合预期 |
| 板级引脚/时钟检查 | `python lab.py qualify --wiring --jobs 5` | 核对 RCC/GPIOB/I²C 寄存器实际写入值 |
| 72 MHz 完整对照 | `python lab.py qualify --cube --wiring --clock 72` | 需 STM32CubeF1；HSE ×9、PCLK1=36 MHz |
| 72 MHz 错配复现 | `python lab.py run --variant clock_values --clock 72` | 沿用 8 MHz 分频值 → `I2C_FREQUENCY` |
| 复核已有证据 | `python lab.py check <批次目录>` | 不重跑仿真，从原始日志重算判定与摘要 |
| 复跑已存固件 | `python lab.py replay demo/comparison` | 不重新编译，复用批次 ELF |
| 对比新旧 ELF | `python lab.py compare before.elf after.elf --scenario scenarios/sht45.json` | 同场景同板卡对照 |
| 改驱动后复测 | `python lab.py retest demo/bme280 --baseline scale --project examples/bme280 --json` | 输出修复、新增失败、仍失败等 `changes` |
| 静态检查工程/ELF | `python lab.py inspect examples/bme280/bosch --clock 72` | 支持目录、`.ioc`、`.uvprojx`、`platformio.ini`、ELF |
| 到货前选型预检 | `python lab.py preflight --all --occupied ADC=0x44 --period-ms 20 --vdd 3.3` | 核对地址冲突、VDD、周期预算 |
| 换型共用场景仿真 | `python lab.py swap --occupied ADC=0x44 --period-ms 20 --vdd 3.3` | 各候选独立仿真，输出 PASS/CONFLICT/FAIL/BLOCKED |
| 故障定位/副本修复 | `python lab.py diagnose demo/aht20 --variant overflow` / `repair ...` | 修复在隔离副本验证，并加测 8 组保留输入 |

### 2.3 MCP（供 AI 助手调用）

```powershell
python lab.py mcp
python lab.py mcp --project examples/bme280/bosch
python lab.py mcp --elf path/to/firmware.elf --sensor aht20 --signals examples/periodic/signals.json
```

客户端配置 stdio 命令后可用工具：`describe_lab`、`preflight`、`run_experiment`、`read_evidence`、`compare_sensors`、`retest_driver`、`diagnose_run`、`try_fix`。
- `describe_lab` 与 `run_experiment` 支持 `clock`（8 或 72）参数；`clock=72` 对随包固件从源码以 PLL ×9 重建。`run_experiment` 另支持可选 `mcu`（`stm32f103` 默认 / `stm32f407`），`mcu="stm32f407"` 可对 SHT45/AHT20/BME280 运行 F4 16 MHz profile。
- 外部固件用 `firmware="external"`（配 `--elf`），工程驱动用 `firmware="project"`（配 `--project`）。
- 基础集成也可直接调 CLI 加 `--json` 解析输出，不依赖 `mcp` 包。
- 在线联调已实测：在隔离环境安装 `mcp 2.4.1` 后，用该解释器执行 `python tools/mcp_smoke.py` 完成 stdio 握手、8 工具检查、3 次 `run_experiment`（F103 SHT45、F4 SHT45、F4 BME280 均 PASS，并经 `check_run` 与 `read_evidence` 复核），并走通修复闭环（`run_experiment(swapped)` FAIL → `diagnose_run` 报 8 项 `BYTE_ORDER` → `try_fix` 主输入与 8 个额外 holdout 输入全部修复 → `retest_driver` 退出码 0，两批均经 `check_run` 复核）。

## 3. 时钟与板级配置规则

- 默认 8 MHz HSI：I²C1 CR2.FREQ=8、CCR=40、TRISE=9。`--clock 72`：8 MHz HSE ×9，PCLK1=36 MHz，期望值 FREQ=36、CCR=180、TRISE=37。
- `--clock` 可用于 `run`、`qualify`、`compare`、`inspect`。
- 时钟模型加载 [platform/LabF103Rcc.cs](../platform/LabF103Rcc.cs)：HSE 就绪和 PLL 锁定立即成立，不模拟起振/锁定时间与 Flash 等待周期。未开 HSE 就等 PLL 锁定的固件会停在启动阶段并判 **BLOCKED/BOOT**，不会误判通过。
- 板级检查读取每次采样前的 RCC 时钟使能、GPIOB_CRL、RCC_CFGR 与 I²C1 CR1/CR2/CCR/TRISE。失败码：`CLOCK_GATE`、`PIN_MODE`、`I2C_DISABLED`、`I2C_FREQUENCY`、`I2C_CCR`、`I2C_TRISE`；缺启动写入记录判 BLOCKED。
- 预编译 ELF 按所选 `--clock` 运行（`run --elf` 会向 stderr 打印提醒），使用者须确认 ELF 编译目标晶振一致。CFGR 与所选时钟不符时报 `BLOCKED / CLOCK_PROFILE`（消息含实际 `CFGR=0x...` 值与常见原因）；未匹配到 CFGR 错配时保持原通用 BOOT 文案，以保证历史 `evidence.json` 复核（`check`）逐字一致。
- **STM32F4 板级 Profile（`--mcu` 已接入主构建链 run/qualify 与 MCP）**：`python lab.py run --mcu stm32f407 [--sensor sht45|aht20|bme280|hs3001] --variant <...>` 与 `python lab.py qualify --mcu stm32f407 [--sensor ...] [--wiring]` 已开放。本地最小描述 [platform/stm32f4.repl](../platform/stm32f4.repl)（无远端 SVD）配合 [profiles.py](profiles.py) 的 `stm32f407`（固定 16 MHz HSI，CR2/CCR/TRISE = 16/80/17）：SHT45 支持 10 个变体（含 4 个 F4 接线变体）、AHT20 支持 11 个、BME280 支持 9 个（无 `skip_crc`）、HS3001 支持 10 个（`good/stuck/silent/early/swapped/ignore_status` + 4 接线变体）；`--wiring` 的 `qualify` 使用 4 个 F4 接线变体（不含 `clock_values`），四套 `qualify --mcu stm32f407 [--sensor ...] --wiring` 实测全部 MATCH，随包已核对示例见 `demo/f4-sht45`、`demo/f4-aht20`、`demo/f4-bme280`、`demo/f4-hs3001`（`lab.py check` 全过）。F103 默认路径与 `result.json` 字段不变；F4 的 CLI 仍拒绝 `--clock 72`、`--project`、`--driver`、`--signals`、`cube` 等；网页实验台「编辑场景」已接入板卡 MCU 下拉框（仅限内置变体重建，`qualify` 模式与外部工程跨 MCU 仍走 CLI）。MCP `run_experiment` 支持 `mcu` 参数并已通过 `mcp 2.4.1` 在线联调。AHT20 运行时模型 `LabAht20.cs` 的批次 `model_sha256` 已核对与本机资产锁 `aht20-lab-model` 一致（该锁 `redistributable: false` 仅存 `.local`），BME280 上游 `BME280.cs` 源码按精确 commit 入锁 `bme280-upstream-model`（MIT），HS3001 上游 `Sensors/HS3001.cs` 经 `--repo` 真实 HTTP 路径入锁 `hs3001-upstream-model`（MIT）。

### 3.1 上游资产带锁缓存（可选工具）

用 `python tools/fetch_asset.py add ...` 把上游 `.repl` / 外设源文件和 LICENSE 锁到本机 `.local/assets/<名称>/`（不进 Git 或体验 zip），之后用 `python tools/fetch_asset.py verify --name <名称>` 纯离线核对哈希、文件清单、许可证和远端 `ApplySVD` 是否已剔除。支持 `--from-local`（本机目录）、`--git-repo`（本地 git 仓库按 `--ref` 解析精确 commit 读 blob）和 `--repo`（GitHub 固定 tag/commit 的 raw 地址，拒绝 `main`/`master`/`HEAD` 等可变分支）。`.repl` 的 `using` 依赖会自动一并拉取；非 `MIT/Apache-2.0/BSD-2-Clause/BSD-3-Clause/ISC` 的许可会标 `redistributable: false`，仅限 `.local` 本机缓存。`run`/`check` 不会自动读取或联网下载该缓存。

## 4. 接入外部驱动、ELF 与周期变量

1. **上游/自有 C 驱动**：目录放 `openmcu.json`，声明 `sensor`、`sources`，可选 `headers`、`include_dirs`、`defines`、`license`、`transport`（`register` 或 `cube`）。实现 `firmware/sensor.h` 的 `sensor_init` / `sensor_sample`，用 `board.h` 七位地址接口读写。
   - 直接运行示例：`python lab.py run --project examples/sht45/sensirion`
2. **独立 SHT45 解码器**：实现 `sht45.h` 的 `sht45_decode`，执行 `python lab.py run --driver firmware/sht45.c --json`。
3. **完整 ELF/AXF**：`python lab.py run --elf path/to/firmware.elf --clock 72`。要求 Cortex-M3、Flash 64 KiB、RAM 20 KiB、向量表 `0x08000000`、I²C1 + USART1，遵循根 README 的串口目标协议（启动输出 `READY`，收 `R` 回采样行）。
4. **周期固件 SRAM 观察**：固件主循环自主采样时用 `--signals examples/periodic/signals.json` 观察 `sequence`、`status`、`temp`、`rh` 全局变量。需保留符号表；配置映射见根 README「从已有 ELF 观察周期采样变量」。窗口内样本数不为 1、计数停滞或变量缺失均判 BLOCKED。

## 5. 场景输入与故障注入

场景为 1–64 项 JSON 数组，每项含 `name`、`temp`、`rh` 和可选 `fault`：

```json
[
  {"name": "室温", "temp": 25, "rh": 60},
  {"name": "温度字节反序对照", "temp": 20, "rh": 60},
  {"name": "CRC 异常", "temp": 20, "rh": 60, "fault": "temp_crc"},
  {"name": "恢复", "temp": 20, "rh": 60}
]
```

可用 `fault`：`temp_crc`、`rh_crc`、`crc`（AHT20）、`sensor_busy`（AHT20）、`absent`、`busy`、`frame`（给 `raw` 十六进制回放，HS3001 支持 4 字节帧并按状态位给出 OK/BUSY 预期）、`max_delay`（8.3 ms 最慢转换）。模板见 `scenarios/sht45.json`、`aht20.json`、`bme280.json`、`hs3001.json`、`recovery.json`、`timing.json`。

## 6. 证据目录与结果解读

- 每次实验生成独立批次目录（默认 `runs/` 下），含 `scenario.json`、`experiment.resc`、`batch.json`、`result.json`、`index.html` 和 `progress.jsonl`；每个固件版本与每轮均有独立 ELF、Renode 脚本和 `evidence.json`。
- 判定状态区分 **PASS / FAIL / BLOCKED**：BLOCKED 表示环境、启动或证据不足，不能当作驱动功能失败。
- 页面上方及报告 `clock_mhz` 必须与板级面板期望值一致（8 MHz：8/40/9；72 MHz：36/180/37）。
- 仿真与真机结论分开记录：引脚电气特性、上拉、实际起振、测量精度、热漂移和长期稳定性仍需上板实测。可用 `python lab.py uart --log <日志>` 或 `--port COMx` 做串口复核。
- 模型与板卡扩展边界：现阶段支持 STM32F103C8/F407 + SHT45/AHT20/BME280/HS3001（HS3001 在 F103 与 F4 上均为 6 固件变体；F103 另含 `clock_values` 接线变体）。扩展流程已实战验证：锁上游模型（`tools/fetch_asset.py --repo`，HS3001 走真实 HTTP 路径入锁）→ 小步接入 emulator/judge（HS3001 的判定分支与 SHT45 同构：测量请求是零字节写、数据帧 4 字节、无 CRC、状态位在湿度字节高 2 位）→ `qualify --wiring` 全矩阵 → `export_demo.py` 导出 → 文档同步。`.repl` 模型类名带命名空间前缀（`Sensors.HS3001`）；写 `I2C.HS3001` 会让 Renode 1.17.1 平台加载卡死。CMSIS-SVD 只含寄存器描述不含行为、且部分厂商许可限制再分发，不能直接随手打包进仓库。总线故障注入多数挂在 I²C 读写钩子上，与传感器模型内部解耦；完整扩展策略与竞品核对记录在工作区上一级目录的产品计划（本地文档，不在本仓库内）的「板卡与器件扩展的资产策略」一节。
