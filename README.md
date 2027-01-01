# OpenMCU Lab

在传感器到货前，给同一个 STM32F103C8 裸机工程换上不同的温湿度驱动，检查地址、供电、周期、数据换算和异常恢复。OpenMCU Lab 用本地 ARM GCC 和 Renode 运行固件，可由命令行、MCP 或本地网页操作。准备好依赖即可离线运行，免注册和云端额度。

**公开试用版**　[Releases](https://github.com/IamSoCynical/openmcu-lab/releases) 提供 `v0.1.0-trial` 及免环境体验包；问题与建议请提 [Issues](https://github.com/IamSoCynical/openmcu-lab/issues)。从零复跑步骤见下文「第一次运行」。

**第一次体验**　打开[换型实验](demo/swap/index.html)，把周期从 20 改为 2000 ms，再清空已占用地址。候选数量会从 1 变成 2，再变成 3。点 BME280 的第 01 项，环境设定 60 %RH，模型寄存器按校准参数反算得到 60.23 %RH，固件输出也是 60.23 %RH。修改这些预检条件会即时刷新候选，原始采样证据保留在下方。实际重跑使用本地实验台。

**当前验证范围**　同一条直连 I²C1 上每次只接一个候选，地址清单用于计算冲突。测量时间由模拟器寄存器时间戳和总线时钟数估算。四颗芯片（SHT45、AHT20、BME280、HS3001）的精度、真实上拉、引脚复用、电气波形、供电裕量、热漂移与长期稳定性均待实测。扩展新型号不从零自研全套外设/器件模型：复用 Renode 本机或上游开源 `.repl` 与 C# 模型（锁定版本与哈希、核对许可证），把自研力量集中在总线故障注入、独立换算与寄存器审计。该策略已按 [HS3001](demo/hs3001/index.html) 完成首次全链路实战（见上文「资产锁」与扩展边界说明）。

## 打开这次实验

| 报告 | 怎么看 |
|---|---|
| [换型实验](demo/swap/index.html) | SHT45、AHT20、BME280 每颗 11 项驱动检查。示例总线占用 0x44、3.3 V、20 ms，仅 BME280 满足列出的约束。 |
| [上游源码换型](demo/upstream/index.html) | 直接接入 Sensirion、LibDriver 和 Bosch 的 C 源码，三颗各 11/11。打开 AHT20 的首帧可看到额外的状态读取。 |
| [AHT20 故障对照](demo/aht20/index.html) | 7 个版本各 14 项。选择 32 位乘法溢出、忙状态或 CRC，对照同一项的参考帧。 |
| [BME280 补偿对照](demo/bme280/index.html) | 5 个版本各 11 项。查看初始化记录里的 0x60 芯片 ID 及校准系数，比较湿度单位和等待策略。 |
| [HS3001 状态位验证](demo/hs3001/index.html) | 新增器件的完整链路：6 个固件变体加 5 个接线变体各 12 项。测量请求为零字节写，14 位转换最慢 33.9 ms，陈旧状态位帧被好固件拒绝、被忽略状态位的版本接受。 |
| [BME280 修复复测](demo/retest/index.html) | 在适配层故意使用错误的湿度单位，修复后从 2/11 提升到 11/11。[一行差异](demo/retest/change.diff) |
| [AHT20 副本修复](demo/repair-aht20/index.html) · [BME280 副本修复](demo/repair-bme280/index.html) | 分别恢复 7 项和 9 项。展开「额外输入」查看新旧固件在各 8 项未参与诊断的采样点上表现如何。 |
| [三款上游驱动连续测试](demo/recovery-64.html) | 各 64 项，包含连续无应答、负温、湿度边界与恢复。使用 BME280 0x77。 |
| [周期固件 SRAM 对照](demo/periodic/index.html) | 固件自主采样，按变量观察结果，错误版 4/12、修复版 12/12。第 4 项故障时温湿度保留旧值，状态码为 2。 |
| [修复前后对照](demo/comparison/index.html) | 点第 02 列，观察一行字节拼接代码让 −29.71 °C 恢复成 20.00 °C。[修改内容](demo/change.diff) |
| [8 个版本，10 轮验证](demo/controls.html) | 80 次运行、960 个逐项判定。缺陷对照以能被检出为成功条件。 |
| [测量等待对照](demo/timing.html) | 同一个提前读取固件，默认模型返回 25 °C，在模拟 8.3 ms 等待条件下返回通信错误。 |
| [64 步连续实验](demo/long-run.html) | 对照寄存器、Cube HAL 和原厂驱动的异常处理与恢复能力。 |
| [串口帧回放](demo/replay.html) | 参考版通过 4/4，温度字节反序版通过 1/4，跳过 CRC 版通过 3/4。 |
| [引脚与时钟检查](demo/wiring/index.html) | 8 MHz HSI 下 5 个版本各 12 项。PB6/PB7 误设推挽、漏开 I²C1 时钟、CCR 或 TRISE 写错时，Renode 仍返回 25 °C，工具按固件写入的寄存器判失败。 |
| [72 MHz 时钟对照](demo/clock72/index.html) | HSE 8 MHz ×9、PCLK1 36 MHz 下 12 个版本各 12 项。Cube HAL 启动代码通过 12/12，沿用 8 MHz 寄存器值的版本报 I2C_FREQUENCY，其余对照与 8 MHz 一致。 |

下载体验包后，解压再打开以上 HTML。报告独立包含样本、判定和证据，可直接在浏览器中检查。运行本地仿真还需准备 Renode。

**2026 年 12 月 28 日重复性检查**　每个版本运行 10 个独立 Renode 进程。统计单位为每个进程里的每个输入条件。所有 220 次进程的结果都匹配预设对照，包括故意写错的固件和关闭串口的静默版。单一硬件模型重复运行用于检查一致性，物理可靠性待实测。

| 报告 | 独立进程 | 通过 | 检出缺陷 | 静默受阻 |
|---|---:|---:|---:|---:|
| [SHT45](demo/controls.html) | 80 | 570 | 270 | 120 |
| [AHT20](demo/aht20-qualification.html) | 80 | 680 | 300 | 140 |
| [BME280](demo/bme280-qualification.html) | 60 | 290 | 260 | 110 |
| 合计 | 220 | 1540 | 830 | 370 |

## 第一次运行

在 Windows 上双击 **OpenMCU-Lab.cmd** 启动本机实验台（页面右上角 **docs · 怎么做** 随时打开图文操作指南），或在项目目录运行下列命令。Python 3.10+ 可查看和核对报告。复跑预编译固件另需 Renode 1.17.1，编译新驱动另需 ARM GCC。`doctor` 逐项检查 Python、Renode、ARM GCC 以及可选的 STM32CubeF1、MCP SDK 和串口库：缺项时直接打印下载地址、官方 SHA-256、推荐解压目录和环境变量设法，就绪时给出三步首次验证命令；必需工具齐备退出 0，否则退出 2，加 `--json` 可输出结构化状态供脚本调用。

```powershell
python lab.py doctor
python lab.py studio --open
```

默认首页显示「传感器换型」。点击「上游驱动」切换第三方代码。选中矩阵后，用方向键逐项查看，点任一字节可读含义和二进制值。「修改这个样本」定位到对应输入，「编辑场景」支持导入、导出 JSON。「重新运行」使用保存的 ELF。选中缺陷版时会同时运行可用的参考版。切换 BME280 地址会重建示例固件，外部项目请在命令行指定匹配的地址。提交后可看本机进度。

点「接入驱动」，可以选择驱动目录、预编译 ELF / AXF、一个 SHT45 解码器 C 文件或随包的三份上游源码。点「检查输入」核对器件、地址、源文件和检查范围，再选「运行器件专属测试」「代入本次换型实验」或「同条件复测」。可选方式随当前报告和输入而变。换型时使用报告中已保存的条件。目录选择器只向本机服务传递相关文件，限 512 个、合计 6 MiB。普通文件选择是一次性快照，改动磁盘文件后需重新选择。

持续改同一个工程时，把驱动目录拖到 `OpenMCU-Lab.cmd`，或执行 `python lab.py studio --project examples/aht20 --open`。「我的工程」按当前源码重新检查，检查与运行之间如果源文件变化，需重新检查。改完代码后在上一次报告中直接选择同条件复测，可查看新增失败、已修复样本和源码差异。

点击「SHT45 字节序」中修改前的第 01、02、03 项。25 °C 的温度字节是 `66 66`，顺序颠倒也能通过。20 °C 的字节是 `5F 16`，错误驱动输出 −29.71 °C。点「查看修改后同一项」，能看到同一帧对应的正确结果。

命令行执行过 `qualify` 后可从「本机对照批次」打开最新成功批次。SHT45 对照中，选中「过早读取」再打开「编辑场景」，载入「最慢转换对照」，勾选同时跑参考固件，点击「运行新实验」。新实验写入 `runs/studio/`。关掉启动窗口或按 Ctrl+C 可停止本机服务。

单器件实验的「编辑场景」里可以选择时钟（8 MHz · HSI 或 72 MHz · HSE ×9）。时钟与当前实验一致时直接复跑已保存的 ELF；切换时钟时会加载 `platform/LabF103Rcc.cs` 重新编译所选固件：内置版本从内置源码构建，接入的驱动工程或自选 SHT45 解码器则从该批次已核对哈希的源码快照（`projects` 记录）重建。无源码的外部预编译 ELF、SRAM 周期观察实验、复测基线和换型实验不能在网页切换时钟，会提示改用命令行 `--clock`。外部驱动跨时钟重建已实测：把 8 MHz 下 PASS 的 `examples/aht20` 工程批次通过实验台接口切到 72 MHz 从快照重建，AHT20 14 项全部 PASS，批次退出码 0 且通过 `check_run` 复核。页面顶栏、测试计划和板级配置面板（CR2.FREQ / CCR / TRISE 期望值）都按当前实验的时钟显示。也可以执行 `python lab.py studio demo/clock72 --open` 直接把 72 MHz 对照批次作为首页。2026-12-30 已通过实验台网页接口实测两条路径：在 72 MHz 首页复跑参考版通过 12/12、`clock_values` 12 项报 `I2C_FREQUENCY`；在 8 MHz 的引脚实验页切换为 72 MHz 重新编译，参考版通过 12/12、`divider` 12 项报 `I2C_CCR`。

实验台「编辑场景」现在也提供 **板卡 MCU 下拉框**（对应 `--mcu`：`STM32F103C8` 或 `STM32F4 · mcu_profile`）。选 F4 时自动锁定固定 16 MHz HSI 并禁用 72 MHz 选项；跨 MCU（F103 ↔ F4）切换会用目标板的板级源码和链接脚本重新编译所选内置变体（支持 SHT45/AHT20/BME280 的内置版本，不兼容变体或外部工程/SRAM 周期实验会返回 400 并给出可选列表），同一 MCU 且不改时钟时直接复用已保存 ELF 重跑。跨 MCU 复跑由网页生成 `mode=test` 批次（资格矩阵 `qualify` 仍用 CLI `lab.py qualify --mcu ...`）。网页顶部「实验切换」导航也已加入「F4 SHT45 验证」「F4 AHT20 验证」「F4 BME280 验证」三个示例。2026-12-30 已通过真实本地服务 HTTP 接口实测：从 `demo/clock72`（72 MHz F103）跨 MCU 切到 F4 重编译参考版得到 PASS、`mcu_profile=stm32f407` 且 `check` 通过；随后在生成的 F4 页面上不传 `mcu` 再次 POST `/run`，自动继承 F4 重跑并通过 `check`；对 F4 提交 `clock=72` 返回 HTTP 400 明确提示。

顶栏右上角常驻 **docs · 怎么做** 按钮（离线双击打开的静态 HTML 报告里也有），点开即读内置中文操作指南：三分钟上手、板卡 MCU 与时钟选择规则、场景故障条件含义表、PASS/FAIL/BLOCKED 与常见失败码速查及对应修法、顶栏各按钮说明、可直接复制的命令行等价命令、上游模型资产锁用法和 MCP 自检，以及仿真与真机的证据边界。

独立 HTML 支持查看、切换轮次、核对字节、导入和导出场景。网页服务只绑定本机回环地址。下列命令依次复核随附换型证据、用预编译 ELF 复跑和编译上游驱动重测。最后一条可用单行执行。

```powershell
python lab.py check demo/swap
python lab.py replay demo/swap
python lab.py swap --occupied ADC=0x44 --vdd 3.3 --period-ms 20 --project examples/sht45/sensirion --project examples/aht20/libdriver --project examples/bme280/bosch
```

### 换型与预检

```powershell
python lab.py preflight --all --occupied ADC=0x44 --period-ms 20 --vdd 3.3
python lab.py swap --occupied ADC=0x44 --period-ms 20 --vdd 3.3
python lab.py swap --sensor sht45 --sensor bme280 --bme-address 0x77 --vdd 3.3 --period-ms 100 --json
python lab.py swap --image sht45=demo/comparison/after/firmware.elf --vdd 3.3 --period-ms 2000
```

`preflight --all` 使用示例等待和总线字节数。`swap` 默认使用[11 项共用输入](scenarios/swap.json)。每颗器件分别生成一套板卡描述、固件、串口和寄存器记录。`--project` 为对应器件提供源码，`--image` 提供带实验协议的 ELF。未指定的候选使用内置驱动。重复 `--sensor` 可限定 2 至 3 个候选。自定义输入须在所有候选的温湿度和故障能力交集内。多个驱动共用同一份场景文件摘要。

换型结果的 `preflight` 记录电压、地址和时间条件，`entries` 给出各固件实际结果，`outcomes` 汇总为条件相符 PASS、冲突 CONFLICT、缺少条件 INCOMPLETE、驱动失败 FAIL 或证据受阻 BLOCKED。供电和周期留空时，仅检查已给出的条件。命令退出 0 表示仿真全部通过且至少一个候选未发现确定冲突，可能仍缺条件。全部冲突或有功能失败返回 1，仿真受阻或只有故障样本而无可测正常数据返回 2。单器件预检出现确定冲突返回 1，全部预检以所有候选都冲突时返回 1。

| 器件 | 地址与芯片供电 | 固定等待策略 | 协议和实测范围 |
|---|---|---|---|
| SHT45-AD1B | 0x44，1.08–3.6 V | 检查 8.3 ms，示例 10 ms | Renode 模型，0xFD 单次高重复性测量，6 字节，两个独立 CRC |
| AHT20 | 0x38，2.2–5.5 V | 等待 80 ms 后检查状态，示例 81 ms | 本地 C# 外设，已校准上电、0xAC 33 00、忙状态和 7 字节 CRC。控制自热建议周期大于 1 秒 |
| BME280 | 0x76 或 0x77，VDD 1.71–3.6 V | 温湿压各 ×1 的 9.3 ms，示例 10 ms | Renode 模型，强制模式 0x25，校准区 26 + 7 字节，读 0xF7 起的 8 字节。仅验收温湿度整数补偿，压力未验收 |
| HS3001 | 0x44，VDD 2.3–5.5 V | 14 位 RH+T 最慢 33.9 ms，示例等待 35 ms | Renode 模型（`Sensors.HS3001`），测量请求为零字节写，数据帧 4 字节大端、无 CRC，湿度字节高 2 位为状态位（00 有效 / 01 陈旧）。上电首个测量丢弃，分辨率 8–14 位可配置（本实验固定 14 位） |

周期估算取正常通过样本中最大的寄存器等待间隔和最多的总线字节数。按 100 kHz、每字节 9 个时钟估算，另需起停、软件和总线竞争余量。基础传输分别为 81、108 和 126 个时钟，LibDriver AHT20 增加单独一次状态读取，达到 126 个。预检不模拟供电变化或与第二个真实从设备的总线争用。BME280 的 SDO 接 GND 为 0x76，接 VDDIO 为 0x77，另核对 VDDIO 和 CSB。AHT20 的未校准上电分支、真实器件响应和任意轮询重试策略待实测。

### 复现一次修复

体验包的 `demo/comparison` 保留修改前后的两个本项目生成的 ELF、同一组输入、串口记录和寄存器日志。复制时把日志开头的本机绝对目录替换为 `[local]`，同步更新相应日志摘要。其余数据沿用实际实验输出。该示例使用本项目的寄存器实现，两个版本都能单独执行。第一个命令只用 Python 标准库，后两条另需本地 Renode 1.17.1。

```powershell
python lab.py check demo/comparison
python lab.py replay demo/comparison
python lab.py studio demo/comparison --open
```

进入实验台后，在「选型预检」中点「填入冲突示例」再点「检查条件」。试改传感器供电、采样周期和同总线地址。实验台与 CLI 共用检查条件。

## 直接运行实验

```powershell
python lab.py run
python lab.py run --variant swapped --json
python lab.py run --variant early --scenario scenarios/timing.json
python lab.py run --scenario scenarios/recovery.json
python lab.py qualify --rounds 10 --jobs 6
```

每次都创建独立目录并保留记录。第二、三条命令演示有缺陷的固件，预期退出码为 1。`--json` 会把运行目录、固件摘要、逐项结果和诊断提示交给调用方。

### 引脚与时钟检查

```powershell
python lab.py qualify --wiring --jobs 5
python lab.py qualify --cube --wiring --clock 72
python lab.py run --variant clock_values --clock 72
python lab.py inspect --clock 72
```

实验台每次采样前读取固件实际写入的 RCC 时钟使能、GPIOB_CRL、RCC_CFGR 和 I²C1 的 CR1、CR2、CCR、TRISE。配置有问题时，即使模拟器仍返回正确读数，该项也判失败并给出对应代码：`CLOCK_GATE`、`PIN_MODE`、`I2C_DISABLED`、`I2C_FREQUENCY`、`I2C_CCR`、`I2C_TRISE`。缺少启动期间的写入记录判受阻。该检查只核对寄存器值，上拉、实际引脚连通、总线波形和时钟起振时间仍需上板。

`--clock 72` 用于使用外部 8 MHz 晶振和 PLL ×9 的工程，此时 PCLK1 为 36 MHz，CR2.FREQ 应为 36、CCR 为 180、TRISE 为 37；默认的 8 MHz HSI 分别为 8、40、9。该配置加载 [LabF103Rcc.cs](platform/LabF103Rcc.cs)，记录 HSE、PLL 使能和系统时钟切换状态，HSE 就绪和 PLL 锁定立即成立，不模拟起振、锁定时间和 Flash 等待周期。随包示例和 Cube HAL 构建在两种时钟下各验证一次，AHT20、BME280 在 72 MHz 下寄存器版和 Cube HAL 版分别通过 14 项和 11 项。预编译 ELF 按所选时钟运行，须自行确认它与目标板的晶振配置一致（`run --elf` 会在标准错误输出一行时钟一致性提醒，不影响 `--json` 解析）。若固件时钟树 CFGR 与所选时钟不符，板级检查判 `BLOCKED / CLOCK_PROFILE` 并在消息中给出实际 CFGR 十六进制值与常见原因；启动早期已访问 I²C 却仍收不到 READY 且 CFGR 不符时也判 `CLOCK_PROFILE`，否则保留通用 BOOT 提示以维持历史证据复核一致。未开启 HSE 就等待 PLL 锁定的固件停在启动阶段，报告为受阻，不会判通过。在实验台网页的「编辑场景」中也能切换 8 MHz / 72 MHz，详见上文「第一次运行」。

| 命令 | 用途 | 退出语义 |
|---|---|---|
| `run` | 运行一个固件，默认使用寄存器参考版。`--clock 72` 选择 PLL ×9 时钟 | 0 全过，1 有失败，2 证据不足或环境受阻 |
| `qualify` | 验证测试台能否识别所有预置对照。`--wiring` 加入板级配置对照，`--cube` 加入 Cube HAL 构建 | 0 全部符合预期，1 存在不符，2 任务受阻 |
| `check <批次目录>` | 从原始日志重新判定，核对输入、ELF、监视脚本与每轮证据 | 0 证据一致，另显示被核对批次的退出码 |
| `report <批次目录>` | 验证证据并重新生成独立 HTML | 0 生成成功 |
| `replay <批次目录>` | 复用已保存的固件，可重复指定 `--variant`，可传新场景 | 按所选固件结果判定，复跑修复对照时沿用修改后判定 |
| `compare <旧.elf> <新.elf>` | 同时复测两个固件，观察已修复和新增失败 | 两边证据齐备时按新固件判定，任一受阻返回 2 |
| `retest <批次> --project <目录>` | 从旧批次读取场景、板型、固件和地址，编译当前驱动并对照 | 同 compare。也可改用 `--elf` 或 `--variant` |
| `inspect <路径>` | 只读检查驱动目录、清单、IDE 配置或 ELF。`--clock 72` 显示 PLL ×9 配置下的检查计划 | 成功读取返回 0，目标板冲突见各配置的 status，输入无效返回 2 |
| `diagnose <批次>` | 用真实读回的字节复算失败假设，给出匹配样本及可定位的代码行 | 按所选版本的判定返回 0、1、2 |
| `repair <批次>` | 在隔离副本上尝试一次有明确对应关系的换算修复 | 原用例与额外 8 组均通过且复现了旧错误才返回 0，有失败返回 1，证据或源码不足返回 2 |
| `swap` | 单独连接各候选，复核同一批输入 | 退出语义见上方换型与预检 |

### 板级 Profile：lab.py run --mcu stm32f407

```powershell
python lab.py run --mcu stm32f407 --variant good
python lab.py run --mcu stm32f407 --sensor aht20 --variant ignore_busy
python lab.py qualify --mcu stm32f407 --wiring --jobs 6
python lab.py check <批次目录>
python lab.py replay <批次目录>
python -m openmcu.f4_spike --output runs/f4-spike
```

除了默认的 `stm32f103`，主命令行 `run` 现在可以选择 `--mcu stm32f407`（配置集中在 [openmcu/profiles.py](openmcu/profiles.py) 的 `stm32f407` 项，兼容旧别名 `stm32f407-spike`）。它使用本地最小平台描述 [platform/stm32f4.repl](platform/stm32f4.repl)（地址与模型类取自本机 Renode 1.17.1 `cpus/stm32f4.repl`，剔除远端 `ApplySVD`，挂 Renode 内置 SHT45），固定 **16 MHz HSI**：I²C1 CR2.FREQ/CCR/TRISE 期望为 16/80/17，USART1 在 `0x40011000`，I²C1 在 `0x40005400`，PB6/PB7 用 MODER+AFRL+OTYPER 配置。

- 不传 `--mcu` 时默认 `stm32f103`，编译参数、`result.json` 字段、`check` 重算与历史证据完全不变；F4 批次会额外写入 `mcu_profile` 字段，`check` 和 `replay` 自动按该字段沿用 F4 规则。`replay` 同时会沿用原批次的时钟配置（本次顺手修复了 `replay` 因 `args.clock` 未定义而报错的问题）。
- 支持的传感器为 `SHT45`（0x44）、`AHT20`（0x38）、`BME280`（默认 0x76，可选 0x77）和 `HS3001`（0x44，与 SHT45 同地址）。`run` 支持内置 SHT45 变体（`good/swapped/stuck/skip_crc/early/silent`）、AHT20 内置变体（`good/stuck/silent/early/skip_crc/ignore_busy/overflow`）、BME280 内置变体（`good/stuck/silent/early/scale`）、HS3001 内置变体（`good/stuck/silent/early/swapped/ignore_status`）以及四种 F4 板级接线变体（`no_clock/push_pull/divider/rise`），另支持 `--elf`（F4 内存几何校验，已用 SHT45 ELF 实测）与 `--scenario`。
- **`qualify --mcu stm32f407` 已开放**（`--wiring` 对应上述 4 个 F4 接线变体，不含 F103 专属的 `clock_values`）：F103 专用的 `expected_codes` 期望判据经核对为传感器/驱动语义级期望，在 F4 上原样适用。实测四套全矩阵（含 `--wiring`）全部 **MATCH、退出码 0**，并已导出为随包可核对报告：[F4 SHT45 10 变体](demo/f4-sht45/index.html)（12 步，120 项全符）、[F4 AHT20 11 变体](demo/f4-aht20/index.html)（14 步，154 项全符，含 `sensor_busy`/`crc`/`ignore_busy`/`overflow`）、[F4 BME280 9 变体](demo/f4-bme280/index.html)（11 步，99 项全符；BME280 本身无 `skip_crc` 对照）、[F4 HS3001 10 变体](demo/f4-hs3001/index.html)（12 步，120 项全符，含状态位陈旧帧与 4 个接线变体）。对应命令 `python lab.py check demo/f4-sht45`、`demo/f4-aht20`、`demo/f4-bme280`、`demo/f4-hs3001` 均返回 0。
- 不支持组合：`--mcu stm32f407` 与 `--clock 72`（F4 固定 16 MHz HSI，不传或传默认 `--clock 8` 即可）、外部 `--project`、`--driver`、`--signals` 以及 `cube`/`sensirion`/`clock_values` 组合仍拒绝并返回退出码 2 的明确原因；网页实验台的「编辑场景」已支持板卡 MCU 下拉框（仅限内置变体，详见上文「第一次运行」），网页端外部工程跨 MCU、`qualify` 资格模式仍未开放。MCP 的 `run_experiment` 已支持可选 `mcu` 参数（见「AI 调用」）。
- 报告页板级面板对 F4 快照改显 `AHB1ENR`、MODER/AFRL、OTYPER 开漏位和 16/80/17 时序期望；F103 面板分支未改。F4 适配仍然只在隔离构建副本里修改 `board.c` 并生成 `src/stm32f4.ld`（`-mcpu=cortex-m4`），仓库内 `firmware/` 不改，F4 也未新增 C# 外设模型。
- 实测（Renode 1.17.1）：主链 8 个对照 `good`（PASS，退出码 0）、`swapped`（`BYTE_ORDER`）、`skip_crc`（`BAD_CRC_ACCEPTED`）、`early`（`EARLY_READ`）、`divider`（功能读数仍正确，板级检查全项判 `I2C_CCR`）、`push_pull`（`PIN_MODE`）、`no_clock`（`CLOCK_GATE`）、`silent`（`BLOCKED`/`BOOT`，退出码 2）结果均符合语义，8 个批次的 `python lab.py check` 全部返回 0 且生成了 `index.html`；F4 批次 `replay`（退出码 0）与 F4 `--elf` 运行+`check` 也已实测通过。证据保存在本机 `runs/`（不进 Git 和体验 zip）。

上游模型实测边界保持不变：上游 `cpus/stm32f4.repl` 自带远端 SVD 下载语句（离线复算必须剔除或本地化）；`STM32F4_RCC` 不配 `rtcPeripheral` 时加载平台会卡住，补上本地 RTC 实例即可；Renode 1.17.1 的 `STM32_GPIOPort` 不存储 OTYPER（offset 0x4 写入报 unhandled），因此通过挂 `sysbus.gpioPortB` 写钩子记录固件的 OTYPER 写入用于开漏审计。

### 上游资产带锁获取与离线核验：tools/fetch_asset.py

[tools/fetch_asset.py](tools/fetch_asset.py)（核心逻辑在 `openmcu/assets.py`）只在主动添加新板/新器件时获取一次资产并写 `assets.lock.json`，日常 `run`、`check` 和 `verify` 全程离线、绝不联网拉模型。默认缓存目录为 `.local/assets/<名称>/`（不进 Git，也不进体验 zip）：

```powershell
# 1. 从本机目录导入（如已解压的 Renode portable 根目录），自动解析 .repl 的 using 链
python tools/fetch_asset.py add --name my-f4 --from-local .local/renode_1.17.1-portable --origin-label renode-1.17.1-portable --archive-sha256 226e7f984e9532847733ef3befe11063a225991e6ad7e7c1423d1f59edf2e744 --file platforms/boards/stm32f4_discovery.repl --spdx MIT --license-file .local/renode_1.17.1-portable/licenses/renode-license

# 2. 从本地 git 仓库按精确 commit 读取 blob（工作区有未提交改动也不影响）
python tools/fetch_asset.py add --name my-f4-git --git-repo <本地仓库路径> --ref <tag或commit> --file platforms/cpus/stm32f4.repl --spdx MIT --license-path LICENSE

# 3. 从 GitHub 固定 tag/commit 拉取（拒绝 main/master/HEAD 等可变分支名）
python tools/fetch_asset.py add --name my-f4-http --repo <owner/repo> --ref <tag或commit> --file platforms/cpus/stm32f4.repl --spdx MIT --license-path LICENSE

# 4. 离线核验本地缓存（不联网）
python tools/fetch_asset.py verify --name my-f4

锁文件与许可证规则：
- `.repl` 中未注释的远端 `ApplySVD @http...` 行会在入库时注释掉并记录 URL；`assets.lock.json` 同时保存原始上游字节哈希 `upstream_sha256` 与落盘（净化后）文件哈希 `sha256` 及字节数。资产名做了字符白名单校验，拒绝路径穿越。
- 一并归档 LICENSE 文本并校验其哈希。SPDX 属于 `MIT / Apache-2.0 / BSD-2-Clause / BSD-3-Clause / ISC` 时 `redistributable` 记为 `true`，其他许可（如厂商专有 SVD）仍允许锁进 `.local` 本机缓存但标记 `redistributable: false`，不得放进 Git 或公开分发包。
- `verify` 离线检查：LICENSE 哈希、每个缓存文件的大小与 SHA-256、`files/` 下没有清单外多出的文件、以及所有 `.repl` 中不存在仍生效的远端 `ApplySVD`（即使伪造锁文件哈希也过不了这项）。核验失败或拉取失败返回退出码 2，并输出具体原因（成功输出 JSON 并返回 0）。

实测边界：本机已用真实 Renode 1.17.1 便携目录导入 `platforms/boards/stm32f4_discovery.repl`，自动带出 `using` 的 `cpus/stm32f4.repl`（共 2 个文件）、剔除 1 处远端 SVD 并归档 `renode-license`（MIT），随后 `verify` 通过；缓存位于本机 `.local/assets/renode-stm32f4-discovery/`。**2027-01-01 网络放行后已完成 `--repo` 真实公网复测**：`fetch_asset.py add --repo renode/renode-infrastructure --ref <commit>` 经 `raw.githubusercontent.com` 实际下载 HS3001 模型源码并入锁（下条），`verify` 离线复核通过，锁内 SHA-256 与同 commit 的 GitHub API base64 下载逐字节交叉一致；`--from-local` 与 `--git-repo` 两条离线/本机路径此前已实测和单测覆盖。

本轮还用 `fetch_asset.py` 为三颗传感器模型建立了锁定缓存（均离线 `verify` 通过）：
- `bme280-upstream-model`：锁定上游 Renode `BME280.cs`（精确 commit `137582ff0564c25f0bf3ea24870018c87a66f88c`，MIT）。本机原有文件先与 GitHub API 元数据交叉核验（解码后逐字节相等，git blob SHA-1 为 `db85485a0c240b1b5ac2b003538f9b8405464689`），再经 `fetch_asset` 入锁。运行时 F4 BME280 用 Renode 二进制内置 `I2C.BME280` 模型（未重复 `include` 同名 C# 类），锁文件固定并证明其上游源码版本凭据。
- `aht20-lab-model`：锁定 F4 AHT20 运行时实际 `include` 的 [platform/LabAht20.cs](platform/LabAht20.cs)（SHA-256 `6088a16304ccd284…`）。因仓库未声明独立宽松分发许可，SPDX 记为 `LicenseRef-Project-Local`、`redistributable: false`，只留在 `.local` 缓存——这也实测了非白名单许可限制规则。F4 AHT20 批次的 `result.json` 里 `model_sha256` 已核对与锁文件哈希**完全相等**。
- `hs3001-upstream-model`：**首次走通 `--repo` 真实 HTTP 路径**锁定上游 Renode `Sensors/HS3001.cs`（精确 commit `137582ff0564c25f0bf3ea24870018c87a66f88c`，MIT，SHA-256 `18b9de19…`，git blob SHA-1 `11e79431…` 与 GitHub API 元数据交叉一致）。F103/F4 的 HS3001 运行时都用 Renode 二进制内置模型，`.repl` 声明写作 `Sensors.HS3001`——注意写成 `I2C.HS3001` 会让 1.17.1 的平台加载卡死（命名空间解析问题），必须带 `Sensors.` 前缀。

### 到货前检查选型

```powershell
python lab.py preflight --occupied OLED=0x3c --vdd 3.3 --wait-ms 10 --period-ms 20
python lab.py preflight --occupied ADC=0x44 --vdd 5 --wait-ms 2 --period-ms 8
```

第二条演示同一条直连总线上的地址冲突、芯片引脚供电和时间预算问题。预检只核对传入的条件。电压指传感器芯片 VDD，带稳压或电平转换的模块需核对模块电路。按本例 100 kHz、单次 0xFD、命令与读回不重叠计算，9 个字节共 81 个 SCL 时钟，占用约 0.81 ms。设定 10 ms 等待时，周期还要留出超过 10.81 ms 的时间，另计起停、软件和总线竞争开销。超过这个下限仅代表排除了一个确定的时间冲突。

### 接入自己的驱动

```powershell
python lab.py inspect examples
python lab.py inspect examples/bme280/bosch
python lab.py run --project examples/bme280/bosch --address 0x77
python lab.py run --project examples/aht20/libdriver
python lab.py run --project examples/sht45/sensirion
python lab.py run --project examples/hs3001
python lab.py run --project examples/aht20
python lab.py retest demo/bme280 --baseline scale --project examples/bme280 --json
```

**已有上游源码**　原样指向以下目录即可。平台识别文件布局，复制指定的 C 文件和头文件到新批次，并编译项目提供的板级适配层。随附每个上游的最小源文件集合与许可，首轮在各自仓库原目录验证过一次。

| 入口 | 适配方式和范围 |
|---|---|
| [Sensirion 1.1.0](examples/sht45/sensirion) | 使用原厂高精度测量函数。原厂以近似公式返回千分位，适配层转为百分位。 |
| [LibDriver AHT20 v1.0.6](examples/aht20/libdriver) | 使用上游初始化、触发、单字节状态、CRC 和原始字解析。上游湿度接口返回整数百分比，适配层用上游解析的 20 位原始值生成两位小数。 |
| [Bosch SensorAPI v3.5.1](examples/bme280/bosch) | 通过 [适配层](examples/bme280/adapter.c) 调用上游初始化、寄存器访问和数据补偿，启用整数 API，湿度以每 %RH 1024 格换算。 |

**已有工程**　`inspect` 能读取 CubeMX 的 .ioc、Keil 的 .uvprojx 或 .uvproj、PlatformIO 的 platformio.ini，列出已知 MCU、引脚、时钟、冲突和待确认项。还可识别 ELF 或 AXF 加载布局和最多 150 个可观测 SRAM 符号。IDE 数据仅作静态线索，实际仿真通过驱动清单或协议兼容的固件执行。目录中只有一份可识别驱动时可直接 `run --project`，多份时指向其中一个子目录。扫描限 8 层、16000 个文件，跳过本地依赖和实验结果目录。

**自有 C 驱动**　在工程根目录提供 [openmcu.json](examples/aht20/openmcu.json)，声明 `sensor`、`sources` 及可选 `headers`、`include_dirs`、整数宏 `defines`、`license` 和 `transport`（register 或 cube）。路径相对清单目录。列出的源码目录和包含目录直属的 .h 自动复制。填写 [sensor.h](firmware/sensor.h) 的 `sensor_init` 和 `sensor_sample`，用 [board.h](firmware/board.h) 的七位地址接口读写，保留原始帧后再解码。编译在独立目录进行，沿用实验板启动、I²C、串口和链接脚本。可参考 [AHT20 适配实例](examples/aht20/adapter.c)。

`retest` 指定多版本基线时用 `--baseline`，换型实验选具体器件子目录，例如 `demo/swap/bme280`。输出 `changes` 区分修复、新增失败、仍失败、受阻与重新获得观测的样本。能读取两边项目输入时保存源码差异，原工程与旧批次保留。也可用 `--driver` 接入单个 SHT45 解码器。

### 从故障定位到复测

在实验台选择「AHT20 忙态与校验」的「32 位乘法溢出」，查看 60.00 %RH 如何变成 19.04 %RH。点「在副本中验证修复」会重编译一份候选，分别用原输入和另 8 个温湿度点运行修复前后的 ELF。报告提供差异下载和额外样本明细。本地实验台可显示源码位置，独立报告省略源码内容。

```powershell
python lab.py diagnose demo/aht20 --variant overflow
python lab.py repair demo/aht20 --variant overflow
python lab.py repair demo/bme280 --variant scale --json
python lab.py retest demo/comparison --baseline before --driver firmware/sht45.c
```

第一条诊断命令预期退出 1。自动改动采用确定性规则，当前处理 SHT45 温度字节顺序、AHT20 乘法溢出、Bosch 整数湿度单位。至少两个不同期望值要支持同一个假设，所有失败样本均需吻合，且可定位到唯一的支持表达式。ELF 单独导入、证据受阻或多个疑点时使用人工复核。输入带源码时以实验快照为基线，候选与差异写入新目录。`check` 还会核对 `holdout` 子实验、两组固件摘要、额外输入及 `repair.json`。新增测试点为固定且与原条件去重的压力样本。

- **验证解码器**。实现 [sht45.h](firmware/sht45.h) 的 `sht45_decode`，将独立 C 文件传给 `--driver`。框架提供启动、总线读写和串口，构建在新目录内进行。输出单位为 0.01 °C、0.01 %RH。
- **验证完整固件**。传入适配本实验协议的 ARM ELF。支持 STM32F103C8、Cortex-M3、64 KiB Flash、20 KiB RAM、向量表在 0x08000000、I²C1、USART1，默认 8 MHz HSI，`--clock 72` 对应 8 MHz HSE 与 PLL ×9。程序检查 ELF 格式、加载范围、栈和复位向量。编译工程由现有 IDE 或构建系统管理。
- **对比两个版本**。新旧 ELF 使用相同场景和板卡配置。优先看失败帧与寄存器记录，再讨论修改。可以使用导出的 JSON 重跑。

```powershell
python lab.py run --driver firmware/sht45.c --json
python lab.py run --elf path/to/firmware.elf
python lab.py compare path/to/before.elf path/to/after.elf --scenario scenarios/sht45.json
```

### 从已有 ELF 观察周期采样变量

固件在主循环更新全局变量时，用 `--signals` 读取 SRAM，直接对照 I²C 数据和变量值。选择「接入驱动 → 已编译的 ELF 或 AXF」，勾选「从 SRAM 读取周期采样变量」，加载[变量配置](examples/periodic/signals.json)或点「填入周期示例配置」。[周期示例入口](examples/periodic/main.c)采用 1 ms SysTick、定时采样和完成计数，复用参考板级函数。三款器件参考版分别通过 12、14、11 项。开发阶段故意使用 10 ms 或 80 ms 窗口观察 40 ms 固件，均判为受阻。

```powershell
python lab.py inspect demo/periodic/after/firmware.elf
python lab.py run --elf demo/periodic/after/firmware.elf --signals examples/periodic/signals.json
python lab.py replay demo/periodic
python lab.py compare demo/periodic/before/firmware.elf demo/periodic/after/firmware.elf --signals examples/periodic/signals.json
python lab.py swap --image sht45=demo/periodic/after/firmware.elf --signals sht45=examples/periodic/signals.json --vdd 3.3 --period-ms 2000
python examples/periodic/build.py --sensor aht20
```

最后一条在新目录构建 ELF 并写入对应的 signals.json。启动和周期窗口按整数毫秒配置，SHT45 与 BME280 示例采用 10 和 40，AHT20 为 120 和 130。启动窗口应在初始化结束后、首次测量前截止。固件采用相同的采样命令与读写约定，单个窗口内恰好完成一个样本。观察模式不向 USART1 发送采样请求。

| 配置字段 | 要求 |
|---|---|
| `sequence` | 每次采样结束后单调加一，含失败样本，按 8、16 或 32 位无符号数回绕 |
| `status`、`codes` | 8、16 或 32 位无符号状态和状态到数值的映射。必须声明 OK 和本次场景涉及的错误状态 |
| `temp`、`rh` | 有符号温度和无符号湿度，16 或 32 位整数，单位 0.01 °C 与 0.01 %RH |
| `boot_ms`、`period_ms` | 启动窗口、单次观测窗口，1 至 2000 ms |

需保留符号表，并提供四个不同的、对齐且可写的全局变量名。ELF 符号表提供地址与宽度，类型、单位和业务含义由映射约定。变量缺失、重复、计数停滞或跳变时返回 BLOCKED。错误状态下只检查状态和总线证据，保留的旧读数不参与当前温湿度判定。MCP 启动参数也支持 `--elf ... --signals ...`，调用时选择 `firmware=external`。

#### 串口目标固件协议

固件在启动窗口内从 USART1 输出 `READY` 并换行。主机每次发送单字节 `R`，固件经 I²C1 执行对应器件的采样命令，在观察窗口内返回一行。SHT45、AHT20、BME280 的启动窗口分别是 10、530、30 ms，单次观察窗口分别是 30、106、35 ms。所有行使用 LF 或 CRLF。AHT20 支持直接读完整帧，或先读一个状态字节再读帧。BME280 要求按示例启动序列读取 ID、软复位、确认状态、获取校准和配置湿度过采样，按 0xF4 写 0x25 后读取 0xF7 起的全帧。其他有效的协议策略需另行适配。

```text
READY
SAMPLE 5F161A872A51 OK 2000 6000
SAMPLE 5F161B872A51 CRC_ERROR
SAMPLE 189999A6000050 OK 2500 6000
STATUS 98 BUSY
SAMPLE FFF6507060D07A9E OK 2500 6023
BUS_ERROR
```

寄存器记录来自仿真器的独立钩子。核对原始帧、实际送入 MCU 的帧、固件上报数据和独立换算结果。固定延时从命令字写入到读地址写入计算。模型会对 CCR、TRISE、ACK、SWRST 等未完整模拟的位给出提示，原始警告保存在报告中。

### 输入场景

一个场景包含 1–64 次采样。每项带名称，温度从 −40 °C 起，SHT45 上限 125 °C，AHT20、BME280 上限 85 °C，湿度范围 0 至 100，最多两位小数。可用 [SHT45](scenarios/sht45.json)、[AHT20](scenarios/aht20.json)、[BME280](scenarios/bme280.json)、[连续异常](scenarios/recovery.json)、[时序对照](scenarios/timing.json) 作为模板。

```json
[
  {"name":"室温", "temp":25, "rh":60},
  {"name":"温度变化", "temp":20, "rh":60},
  {"name":"校验错误", "temp":20, "rh":60, "fault":"temp_crc"},
  {"name":"恢复", "temp":20, "rh":60}
]
```

| fault | 施加的条件 | 预期 |
|---|---|---|
| `none` 或省略 | 模型按设定值返回合法帧 | 换算正确，间隔满足本例要求 |
| `temp_crc`、`rh_crc` | 在读取寄存器时把对应 CRC 的最低位翻转，记录修改前后的字节 | 拒绝坏帧 |
| `crc` | AHT20 整帧 CRC 最低位翻转，兼容先读一次状态的驱动 | 拒绝坏帧 |
| `sensor_busy` | AHT20 状态字第 7 位为 1，模型保留旧数据 | 报 BUSY，下一次正常请求检查恢复 |
| `absent` | 写地址重定向到隔离总线的相邻空地址 | 报 BUS_ERROR |
| `busy` | 发送正确命令后，仅重定向读地址。BME280 模型残留的 0xF7 指针由脚本清理，单独记录 | 报 BUS_ERROR |
| `frame` | raw 为 6、7 或 8 字节十六进制串，按所选器件逐字节回放。temp 和 rh 与反算结果一致。BME280 还需同一份 trim | 按原始帧独立换算，带 CRC 的器件拒绝坏 CRC |
| `max_delay` | 构造 8.3 ms 的最慢转换环境，窗口内的读地址才被重定向 | 等待后读数有效，提前读取会触发无应答 |

`max_delay` 用寄存器访问时间模拟一次保守的延迟条件。手册表 5 对 0xFD 给出典型 6.9 ms 和最大 8.3 ms，最大值的表征条件是 −40 °C 和 1.08 V。实验将 8.3 ms 作为压力场景，25 °C 等输入仅用于控制返回字节。真实器件的实际转换耗时、上拉、边沿、时钟、GPIO 引脚、电源、物理精度和功耗仍需上板。各故障后的下一次正常请求会同时显示前序异常处理与恢复是否有完整证据。

## 到货后的串口复核

[示例日志](demo/recorded.uart) 前三条来自仿真，第四条为合成帧。第一条把 20 °C 错报为 −29.71 °C，第二条误收坏 CRC。第一条命令因此返回 1，同时导出场景。第二条直接使用随包的[同一场景](demo/recorded.json)复跑两个 ELF。日志每行需以 LF 或 CRLF 结尾，缺少终止符时判为证据不足。含 BUS_ERROR 的混合日志也无法整批导出。

```powershell
python lab.py uart --log demo/recorded.uart --save-scenario
python lab.py replay demo/comparison --scenario demo/recorded.json
```

示例板使用 PB6 作 SCL，PB7 作 SDA，USART1 使用 PA9 TX 和 PA10 RX。按实际板卡核对电平、共地和 I²C 上拉。使用已确认的目标板、调试器和串口。固件测试进程只运行本地仿真，真机烧录沿用你的工程工具。

```powershell
python lab.py uart --log path/to/capture.txt
python lab.py uart --port COM7 --samples 5
```

`--save-scenario` 将完整帧转为回放场景，输出 `scenario` 字段给出 JSON 路径。使用 `run --sensor <器件> --scenario <路径>` 复跑。AHT20 仅回放就绪且已校准的完整七字节帧。BME280 须提供同一颗芯片的原始校准块，按 0x88 起 26 字节和 0xE1 起 7 字节的顺序拼成 66 位十六进制串。缺少校准时返回 BLOCKED。回放在启动时送入 trim，采样时送入 raw。下例使用仿真校准值，真机应从自己的读数提取。

```powershell
python lab.py uart --sensor aht20 --log demo/aht20/good/r01/01.uart --save-scenario
python lab.py uart --sensor bme280 --log demo/bme280/good/r01/01.uart --trim 00800080000001000100000000000000000000000040000000006901001421031e --save-scenario
```

将 COM7 换为实际串口。串口模式使用 115200 8N1，向已运行示例协议的目标发送采样请求。`--log` 可检查之前保存的文本。两种模式按健康采样检查换算和适用的 CRC，允许一格显示舍入误差。缺数据、重启和格式错误会单独标出。实物读数的准确性仍需独立温湿度参考。

## AI 调用

基础方式为命令行加 `--json`。也可运行 `python lab.py mcp`，由支持 stdio 的客户端调用（需 Python 包 `mcp>=2.3,<3`，安装见 `pip install -r requirements-mcp.txt`）。新版 SDK 在线联调已补测：在隔离虚拟环境 `.local/mcp-venv` 安装 `mcp 2.4.1` 后，用装有该包的解释器运行 `python tools/mcp_smoke.py`，实测完成真实 stdio 初始化握手、列出全部 8 个工具、`describe_lab`，并分别对 F103 SHT45、F4 SHT45、F4 BME280 调用 `run_experiment` 均得到 PASS，返回的批次在客户端独立执行 `check_run` 与 `read_evidence` 全部一致（F4 SHT45 12/12、F4 BME280 11/11）。同一冒烟脚本还完整走通了 AI 修复闭环：`run_experiment(swapped)` 判 FAIL → `diagnose_run` 识别 8 项 `BYTE_ORDER` → `try_fix` 在原输入 12/12 通过且 8 个未参与诊断的额外输入全部修复 → `retest_driver` 重建替换固件退出码 0，两批结果均由客户端 `check_run` 复核。启动时使用 `--elf path/to/firmware.elf --sensor aht20` 或 `--project examples/bme280/bosch` 为进程指定本地输入。选择 `firmware=external` 或 `firmware=project` 触发。工具负责仿真与复核，源码修改由调用它的 AI 或开发者执行。

| 工具 | 用途 |
|---|---|
| `describe_lab` | 获取芯片范围、目标固件协议和内置场景。`clock=72` 返回 PLL ×9 配置的检查计划 |
| `preflight` | 检查总线地址、VDD 和时间条件 |
| `run_experiment` | 选择固件与场景，返回首个异常、摘要和报告位置。`clock=72` 以 PLL ×9 时钟重新编译并运行随包固件；可选 `mcu="stm32f407"`（默认 `stm32f103`）在 F4 profile 上运行 SHT45/AHT20/BME280 |
| `read_evidence` | 按运行 ID 和从 1 起算的样本号复核证据。换型时用 variant 选器件，复测时用 before 或 after |
| `compare_sensors` | 默认只做选型。simulate=true 使用共用场景，use_project=true 代入已提供工程 |
| `retest_driver` | 按 run 标识取旧固件，对照新编译的工程或指定固件，返回修复和新增失败清单 |
| `diagnose_run` | 复算故障假设，提供与该固件对应的源文件和位置 |
| `try_fix` | 用单次副本修改验证受支持的换算错误，返回两组对照结果、报告和差异路径 |

示例指令可直接发给已具备该工具的助手。

> 先查询板卡支持范围，再运行 swapped 固件。检查第一处失败的原始帧，解释为什么 25 °C 通过。用 good 在相同条件下复测，给出两者的原始字节、温度和仍需真机确认的事项。

> 我的总线上已有 ADC=0x44，芯片供电 3.3 V，目标周期 20 ms。先比较三个温湿度候选，再用同一组输入仿真。用 BME280 的 scale 固件复现湿度量纲错误，读取第一个失败样本，用已指定的 Bosch 工程复测同一输入。列出新增失败和待上板项目。

## 在另一台机器上复现

核心用到 Python 3.10+ 标准库、Renode 和 ARM GCC。当前已验证的组合为 Windows x64、Python 3.11、Renode 1.17.1、ARM GCC 12.3.1。已有兼容 ELF 时可省去编译器。仅打开独立 HTML 报告时只需要浏览器。

1. 将 Renode Windows 便携 ZIP 解压到 `.local`，使 `.local/renode_1.17.1-portable/renode.exe` 存在，或使用 `RENODE` 指向可执行程序。官方 ZIP 的 SHA-256 为 `226e7f984e9532847733ef3befe11063a225991e6ad7e7c1423d1f59edf2e744`。[Renode 1.17.1](https://github.com/renode/renode/releases/tag/v1.17.1)
2. 将 `arm-none-eabi-gcc` 加入 PATH，或设置 `ARM_GCC` 为可执行文件路径。程序也会查找 PlatformIO 的 `toolchain-gccarmnoneeabi`。[Arm GNU Toolchain](https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads)
3. 在项目目录执行 `python lab.py doctor` 和 `python lab.py qualify`。报告保存在命令输出的目录。单独复核一次已保存的实验可使用 `python lab.py check <批次目录>`。

可选项按需准备。

- `--variant cube` 或 `qualify --cube` 使用本地 STM32CubeF1。设置 `STM32CUBE_F1` 指向含 Drivers 的目录，或使用已安装的 PlatformIO 包。本次核对版本为 1.8.7。[STM32CubeF1](https://github.com/STMicroelectronics/STM32CubeF1)
- SHT45 的 `--variant sensirion` 或 `qualify --sensirion` 通过 [适配层](firmware/cube/vendor.c) 对接 Cube HAL，依次查找 SHT4X_DIR、.local/embedded-i2c-sht4x 和随包源码。仅用 `--project examples/sht45/sensirion` 可在寄存器版运行原厂驱动。
- 只有 `mcp` 命令依赖 Python 包 `mcp>=2.3,<3`（执行 `pip install -r requirements-mcp.txt`，缺包时命令给出安装提示并以退出码 2 结束）。只有实物串口采集依赖 `pyserial>=3.5,<4`（`pip install -r requirements-uart.txt`）。
- 用 `python -W error::DeprecationWarning -m unittest discover -s tests -v` 运行判定器回归测试（74 项，在 Python 3.13 下无弃用警告）。重新生成随包体验 zip 用 `python tools/build_preview_zip.py`：脚本固定收录范围、检查脱敏与 Markdown 相对链接，并在解压副本中跑完全部单测和各 demo 批次的 `check` 后才替换 `../OpenMCU-Lab-preview.zip`。用 `python lab.py qualify --cube --sensirion --rounds 10 --jobs 8` 做完整对照。内存有限时可把并发降低到 1 或 2。
- `python lab.py qualify --sensor aht20 --cube` 和 `python lab.py qualify --sensor bme280 --cube` 检查新器件。去掉 `--cube` 即可仅使用 ARM GCC 和 Renode 做对照。分发示例使用 OPENMCU_STRIP_DEBUG=1 重新构建，删除 ELF 调试段中的本机路径。
- `python lab.py qualify --wiring` 检查板级配置对照，不需要 Cube。`python lab.py qualify --cube --wiring --clock 72` 另需 STM32CubeF1，72 MHz 配置每次运行的 Renode 启动时间约为 8 MHz 的两倍。`python lab.py check demo/wiring` 与 `python lab.py check demo/clock72` 复核随包证据。

## 证据和依据

项目文档随功能和测试证据同步维护，见 [文档维护约定](AGENT.md)。在 `openmcu/` 目录内查看源码时，可直接阅读包内操作手册 [openmcu/README.md](openmcu/README.md) 按步骤操作。

单器件批次保存 `scenario.json`、`experiment.resc`、`batch.json`、`progress.jsonl`、`result.json` 和 `index.html`。每个固件有独立的 ELF，每轮有独立的 Renode 配置、监视脚本、原始日志、串口响应和 `evidence.json`。换型时每个器件在各自子目录记录，顶层保存共用条件、结果和独立报告。文件校验用于发现误改和版本混用。分享可用单个 HTML。原始日志和调试版固件可能包含本机路径。随包 demo 对日志的两个路径前缀脱敏，重新计算摘要并复核判定。

- [SHT4x 数据手册 v7.3](https://sensirion.com/media/documents/33FD6951/6A7C10A0/HT_DS_Datasheet_SHT4x_V7.3.pdf) 的表 4、表 5、第 4.6 节和订货表给出供电、测量时间、换算及料号。
- [SHT45 模型](https://github.com/renode/renode-infrastructure/blob/137582ff0564c25f0bf3ea24870018c87a66f88c/src/Emulator/Peripherals/Peripherals/I2C/SHT45.cs) 与 [STM32F1 I²C 模型](https://github.com/renode/renode-infrastructure/blob/137582ff0564c25f0bf3ea24870018c87a66f88c/src/Emulator/Peripherals/Peripherals/I2C/STM32F1_I2C.cs) 对应 Renode 1.17.1。平台采用独立的 [本地板卡描述](platform/stm32f103.repl)，仅映射示例需要的寄存器和外设。
- [ASAIR AHT20 英文手册 v1.0](https://github.com/libdriver/aht20/blob/a47c19545a8885d6c9a2fd7294157dfc623da1b0/datasheet/aht20_datasheet.pdf) 的表 2、表 3、§4.4、§7.4 与 §8 用于核对等待、状态位、CRC、自热和换算。[本地模型](platform/LabAht20.cs)
- [Bosch BME280 手册 1.24](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf) 的 §4.2、§6.2、§9.1 用于核对补偿、地址及等待时间。[Renode BME280 模型](https://github.com/renode/renode-infrastructure/blob/137582ff0564c25f0bf3ea24870018c87a66f88c/src/Emulator/Peripherals/Peripherals/I2C/BME280.cs)
- [Renesas HS300x 数据手册 R36DS0010EU0701](https://www.renesas.cn/zh/document/dst/hs3xxx-datasheet) 的 §6.4–6.7 与 §7 用于核对测量请求（零字节写）、4 字节数据帧、状态位、14 位转换最慢 33.9 ms 及换算公式。[Renode HS3001 模型](https://github.com/renode/renode-infrastructure/blob/137582ff0564c25f0bf3ea24870018c87a66f88c/src/Emulator/Peripherals/Peripherals/Sensors/HS3001.cs)
- [Sensirion 1.1.0](https://github.com/Sensirion/embedded-i2c-sht4x/tree/8e16a39098725bd53284b9a68268567f1315a1b4) · [BSD-3-Clause](examples/sht45/sensirion/LICENSE)
- [LibDriver v1.0.6](https://github.com/libdriver/aht20/tree/a47c19545a8885d6c9a2fd7294157dfc623da1b0) · [MIT](examples/aht20/libdriver/LICENSE)
- [Bosch SensorAPI v3.5.1](https://github.com/boschsensortec/BME280_SensorAPI/tree/3ba9abb813660f900365b56e15cac5b7848bb6c4) · [BSD-3-Clause](examples/bme280/bosch/LICENSE)

## 许可证

本项目以 MIT 许可证发布，见 [LICENSE](LICENSE)。随包携带的第三方驱动与模型源码保留各自许可证与版权声明（见上文来源条目）。Renode 本体不随本文档分发，需自行从官方渠道获取。
