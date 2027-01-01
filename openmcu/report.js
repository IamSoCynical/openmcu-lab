"use strict";

const $ = id => document.getElementById(id);
const data = JSON.parse($("data").textContent);
const names = {PASS: "通过", FAIL: "失败", BLOCKED: "受阻"};
const marks = {PASS: "✓", FAIL: "×", BLOCKED: "−"};
const faultLabels = {
  none: "正常采样", temp_crc: "温度 CRC", rh_crc: "湿度 CRC",
  absent: "写地址无应答", busy: "读地址无应答", max_delay: "最慢转换 8.3 ms", frame: "串口帧回放",
  sensor_busy: "忙状态位", crc: "整帧 CRC"
};
const swap = data.mode === "swap";
const plans = Object.values(data.plans);
const sensorKey = data.sensor || "sht45";
const maxTemp = Math.min(...plans.map(p => p.max_temp));
const faults = Object.fromEntries(Object.entries(faultLabels)
  .filter(([name]) => plans.every(plan => plan.faults.includes(name))));
const fields = {
  sht45: ["温度高字节", "温度低字节", "温度校验", "湿度高字节", "湿度低字节", "湿度校验"],
  aht20: ["状态字", "湿度 [19:12]", "湿度 [11:4]", "湿度 [3:0] · 温度 [19:16]",
          "温度 [15:8]", "温度 [7:0]", "整帧校验"],
  bme280: ["气压 MSB", "气压 LSB", "气压 XLSB", "温度 MSB", "温度 LSB", "温度 XLSB",
           "湿度 MSB", "湿度 LSB"],
  hs3001: ["状态·湿度 [13:8]", "湿度 [7:0]", "温度 [15:8]", "温度 [7:2] · 00"]
};
const limits = {
  sht45: "Renode SHT45 可直接返回数据，额外检查固定等待策略。最慢转换场景按 8.3 ms 窗口模拟无应答，帧回放直接送入 6 个指定字节。",
  aht20: "本地 AHT20 模型模拟上电已校准、单次测量、80 ms 等待和忙状态。CRC 覆盖状态与数据。未校准器件及忙态轮询策略待验证。",
  bme280: "Renode BME280 使用合成校准参数。按 0x88 和 0xE1 两段实读数据复算温湿度，气压仅作占位。读地址故障后，脚本清理模型残留的寄存器指针。",
  hs3001: "Renode HS3001 在读突发时返回 4 字节有效帧。测量请求为零字节写，模型不计时：14 位转换最慢 33.9 ms 由固件等待与判定共同把关，陈旧状态位经帧回放检查。"
};
const presetNames = {sht45: "SHT45 基础验证", aht20: "AHT20 协议验证", bme280: "BME280 补偿验证",
                     hs3001: "HS3001 状态位验证",
                     swap: "换型共用输入", timing: "最慢转换对照", recovery: "连续异常与恢复"};
const drivers = {"bosch-bme280":"Bosch SensorAPI","sensirion-sht4x":"Sensirion SHT4x",
                 "libdriver-aht20":"LibDriver AHT20",project:"独立工程", external:"外部 ELF"};
const qualification = data.mode === "qualify";
const variants = Object.keys(data.images);
const comparison = variants.length === 2 && variants.includes("before") && variants.includes("after");
const clockMhz = data.clock_mhz || 8;
const mcuKey = data.mcu_profile || "stm32f103";
const boardLabel = mcuKey === "stm32f407" ? "STM32F4 (mcu_profile)" : (mcuKey === "stm32f103" ? "STM32F103C8" : mcuKey);
const clockLabel = mcuKey !== "stm32f103" ? "16 MHz HSI" : (clockMhz === 72 ? "72 MHz PLL" : "8 MHz HSI");
const pad = n => String(n).padStart(2, "0");
const number = n => (n / 100).toFixed(2);
const byte = n => n.toString(16).toUpperCase().padStart(2, "0");
const bytes = frame => frame ? frame.match(/../g).join(" ") : "—";

function element(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

let round = 1;
let variant = variants.find(key => data.outcomes?.[key] === "PASS") ||
  variants.find(key => ["swapped","overflow","scale","push_pull"].includes(key)) || variants[0];
const selectedPlan = () => data.plans[swap ? variant : sensorKey];
function entryFor(key) {
  return data.entries.find(item => item.round === round && item.variant === key);
}
function payload(key) {
  return data.payloads[entryFor(key).payload];
}
let selected = Math.max(0, payload(variant).rows.findIndex(row => row.verdict !== "PASS"));
const scenario = payload(variant).rows.map(({name, temp, rh, fault, raw, trim}) => ({name, temp, rh, fault, raw, trim}));
const rawLimits = {sht45:[-45,130],aht20:[-50,150],bme280:[-40,85],hs3001:[-40,85]};
let running = false;
let staged = null;
let invalidBus = false;

function focusCell(key, index, scroll = false) {
  variant = key;
  selected = index;
  drawSample();
  const active = $("matrix").querySelector('[aria-pressed="true"]');
  if (active) {
    const area = $("matrixArea");
    const rect = active.getBoundingClientRect();
    const bounds = area.getBoundingClientRect();
    if (rect.left < bounds.left + 130 || rect.right > bounds.right) {
      area.scrollLeft += rect.left - bounds.left - bounds.width / 2;
    }
  }
  if (scroll) $("detail").scrollIntoView({block: "nearest"});
}

function showNextIssue() {
  const all = variants.flatMap(key => payload(key).rows.map((row,i) => ({key,i,row})));
  const first = all.findIndex(item => item.key === variant && item.i === selected);
  const next = [...all.slice(first + 1), ...all.slice(0, first + 1)].find(item => item.row.verdict !== "PASS");
  if (next) focusCell(next.key, next.i, true);
}

function drawNavigation() {
  for (const [path, title] of Object.entries(data.navigation || {})) {
    const link = element("a",title);
    link.href = path;
    if (path === location.pathname) link.setAttribute("aria-current","page");
    $("switcher").append(link);
  }
  $("switcher").hidden = !$("switcher").childElementCount;
  const current = $("switcher").querySelector("[aria-current]");
  if (current) $("switcher").scrollLeft = current.offsetLeft - 35;
  $("home").hidden = !data.live || location.pathname === "/" || !!current;
}

function busValues() {
  const tokens = $("used").value.split(/[,，\s]+/).filter(Boolean);
  if (!tokens.every(t => /^0x[0-9a-f]{1,2}$/i.test(t) && Number(t) >= 8 && Number(t) <= 119)) {
    throw new Error("已有地址请使用 0x08 至 0x77，多个地址用逗号分隔。");
  }
  if (!$("constraints").checkValidity()) throw new Error("请填写有效的正数，或留空待补充。");
  const c = data.conditions;
  const addresses = {...c.addresses};
  if ("bme280" in addresses) addresses.bme280 = Number($("bmeAddress").value);
  const occupied = tokens.map((t, i) => {
    const known = c.occupied[i];
    if (known && Number(known.split("=").at(-1)) === Number(t)) return known;
    return "模块 " + (i + 1) + "=" + t;
  });
  return {occupied, vdd: $("supply").valueAsNumber || null,
          period_ms: $("interval").valueAsNumber || null, addresses};
}

function optionResult(key, config) {
  const plan = data.plans[key];
  const check = data.preflight[key];
  const occupied = config.occupied.map(s => Number(s.split("=").at(-1)));
  const address = config.addresses[key];
  const reasons = [];
  const floor = Math.max(plan.min_wait_ms,check.wait_ms) + check.bus_clocks / 100;
  const period = Number(floor.toFixed(5));
  const [low,high] = plan.vdd_range;
  if (occupied.includes(address)) reasons.push("地址已占用");
  if (new Set(occupied).size < occupied.length) reasons.push("总线上已有重复地址");
  if (config.vdd != null && (config.vdd < low || config.vdd > high)) reasons.push("供电超出范围");
  if (config.period_ms != null && config.period_ms <= period) reasons.push("周期过短");
  if (config.period_ms != null && config.period_ms < check.publication_window_ms) reasons.push("固件更新过慢");
  const verdicts = data.entries.filter(e => e.variant === key).map(e => e.verdict);
  const changedAddress = data.conditions.addresses[key] !== address;
  const incomplete = config.vdd == null || config.period_ms == null;
  let state = "PASS", label = "条件相符";
  if (reasons.length) {
    state = "FAIL";
    label = reasons.join(" · ");
  } else if (changedAddress) {
    state = "BLOCKED";
    label = "地址已改，需复测";
  } else if (verdicts.includes("BLOCKED") || verdicts.includes("FAIL")) {
    state = verdicts.includes("BLOCKED") ? "BLOCKED" : "FAIL";
    label = "驱动" + names[state];
  } else if (incomplete || check.wait_source === "example") {
    state = "BLOCKED";
    label = incomplete ? "待补充条件" : "待测正常样本";
  }
  const note = key === "aht20" && config.period_ms != null && config.period_ms <= 1000
    ? "降低自热建议周期 > 1 s" : "";
  const alternative = plan.address_choices.find(s => !occupied.includes(Number(s)) && Number(s) !== address);
  const hint = occupied.includes(address) && alternative ? "可尝试 " + alternative : note;
  return {state, label, address, low, high, period, hint};
}

function drawOptions() {
  if (!swap) return;
  let config;
  try {
    config = busValues();
    invalidBus = false;
  } catch (e) {
    invalidBus = true;
    $("selectionNote").textContent = e.message;
    $("selectionNote").classList.add("fail");
    $("title").textContent = "请核对选型条件";
    $("options").replaceChildren();
    $("quick").disabled = true;
    $("edit").disabled = true;
    return;
  }
  $("selectionNote").classList.remove("fail");
  const dirty = JSON.stringify(config) !== JSON.stringify(data.conditions);
  const newAddress = config.addresses.bme280 !== data.conditions.addresses.bme280;
  staged = config;
  const passing = [];
  const cards = variants.map(key => {
    const info = optionResult(key,config);
    if (info.state === "PASS") passing.push(data.plans[key].part);
    const button = element("button",undefined,"candidate");
    button.type = "button";
    button.dataset.sensor = key;
    button.setAttribute("aria-pressed", String(key === variant));
    const top = element("div",undefined,"optionLabel");
    top.append(element("strong",data.plans[key].part),element("span","0x" + byte(info.address)));
    const result = element("div",info.label,"statusLine " + info.state.toLowerCase());
    const spec = element("p",info.low + "–" + info.high + " V  ·  周期 > " + info.period + " ms");
    button.append(top,result,spec);
    const driver = drivers[data.interfaces[key]];
    if (driver) button.append(element("small",driver,"sub"));
    if (data.signalMaps[key]) button.append(element("small","SRAM · " + data.signalMaps[key].period_ms + " ms","sub"));
    if (info.hint) button.append(element("small",info.hint,"sub"));
    button.onclick = () => focusCell(key,selected,true);
    return button;
  });
  $("options").replaceChildren(...cards);
  $("title").textContent = passing.length === 1 ? passing[0] + " 满足已检查条件" :
    passing.length ? passing.length + " 款器件满足已检查条件" : "当前没有已确认的候选器件";
  $("selectionNote").textContent = (dirty ? "条件预览 · 下方保留原实验数据。 " : "") +
    (newAddress ? "切换地址需用本地编译器重建示例固件。 " : "") +
    "周期按固定等待与 100 kHz 总线估算，另留系统余量。";
  $("quick").textContent = newAddress ? "编译并复测" : dirty ? "按新条件复测" : "重新运行";
  $("quick").disabled = running;
  $("edit").disabled = running;
}

function resetBus() {
  const c = data.conditions;
  $("used").value = c.occupied.map(s => s.split("=").at(-1)).join(", ");
  $("supply").value = c.vdd ?? "";
  $("interval").value = c.period_ms ?? "";
  $("bmeLabel").hidden = !("bme280" in c.addresses);
  $("bmeAddress").value = String(c.addresses.bme280 || 118);
  $("bmeAddress").disabled = data.children.bme280?.variant !== "good";
  drawOptions();
}

function drawChanges() {
  if (!data.changes) return;
  const categories = {
    regressed: ["新增失败","fail"], blocked: ["受阻","blocked"], still_failing:["仍失败","fail"],
    fixed: ["已修复","pass"], unblocked:["已恢复输出","pass"]
  };
  const changes = $("changeList");
  $("changeSummary").hidden = false;
  for (const [kind,[title,cls]] of Object.entries(categories)) {
    const list = data.changes[kind];
    if (!list.length) continue;
    const button = element("button",title + " " + list.length + " 项 →",cls);
    let cursor = 0;
    button.onclick = () => {
      const step = list[cursor++ % list.length];
      round = step.round;
      $("round").selectedIndex = round - 1;
      drawMatrix();
      focusCell(kind === "fixed" ? "before" : "after",step.step-1,true);
    };
    changes.append(button);
  }
  if (!changes.childElementCount) changes.append(element("p","两个版本在本次输入上均通过。"));
  if (data.diff) {
    $("patchDetails").hidden = false;
    $("patchText").textContent = data.diff;
    $("savePatch").hidden = data.diff.length >= 64000;
    $("savePatch").onclick = () => downloadFile(data.diff,"change.diff","text/plain");
    if (data.diff.length >= 64000) $("patchText").textContent += "\n仅预览前 64000 个字符，完整文件见实验目录。";
  }
  if (!data.repair) return;
  $("fixTitle").textContent = "副本修复验证 · " + names[data.repair.verdict];
  const {before,after} = data.extra;
  const passed = after.filter(row => row.verdict === "PASS").length;
  $("extraDetails").hidden = false;
  $("extraTitle").textContent = "额外输入 · 修改后通过 " + passed + " / " + after.length;
  const header = element("div",undefined,"extra");
  for (const title of ["温度 / 湿度设定","修改前","修改后"]) header.append(element("span",title));
  $("extraRows").append(header);
  before.forEach((row,i) => {
    const line = element("div",undefined,"extra");
    line.append(element("span",row.temp + " °C / " + row.rh + " %RH"));
    for (const sample of [row,after[i]]) {
      let text = marks[sample.verdict] + " " + resultText(sample);
      if (sample.observed?.status === "OK") text += " / " + number(sample.observed.rh) + " %RH";
      line.append(element("span",text,sample.verdict.toLowerCase()));
    }
    $("extraRows").append(line);
  });
}

function summary() {
  const totals = {PASS: 0, FAIL: 0, BLOCKED: 0};
  for (const entry of data.entries) {
    for (const key of Object.keys(totals)) totals[key] += entry.counts[key] || 0;
  }
  $("environment").textContent = (data.live ? "本地实验台" : "离线实验报告") + " · " + clockLabel;
  $("preflight").hidden = !data.live || swap;
  $("quick").hidden = !data.live;
  drawNavigation();
  $("targetName").textContent = boardLabel + "  /  " + clockLabel + "  /  I²C1  /  " +
    (swap ? "传感器换型" : selectedPlan().part + " · " + selectedPlan().address) +
    (data.signals ? "  /  SRAM" : "");
  document.title = "OpenMCU Lab · " + (swap ? "传感器换型" : selectedPlan().part + " 驱动实验");
  $("matrixTitle").textContent = variants.length > 1 ? "固件对照" : "逐项验证";
  const matched = data.entries.filter(s => s.matched).length;
  if (swap) {
    $("selectionBoard").hidden = false;
    $("matrixTitle").textContent = "同条件驱动验证";
    $("subtitle").textContent = variants.length + " 款器件分别接到独立虚拟板，使用同一组 " + data.steps + " 项输入。";
    $("constraints").onsubmit = e => e.preventDefault();
    $("constraints").oninput = drawOptions;
    $("resetBus").onclick = resetBus;
    resetBus();
  } else if (qualification) {
    $("title").textContent = matched + " / " + data.entries.length + " 次运行符合预期";
    $("subtitle").textContent = variants.length + " 个固件版本 × " + data.rounds +
      " 轮 × " + data.steps + " 项场景。缺陷版应被检出，静默版应标为受阻。";
  } else if (comparison) {
    const count = key => data.entries.filter(s => s.variant === key)
      .reduce((n, s) => n + (s.counts.PASS || 0), 0);
    const total = data.steps * data.rounds;
    $("title").textContent = "通过项 " + count("before") + " / " + total +
      " → " + count("after") + " / " + total;
    let fixed = 0, regressed = 0;
    for (const before of data.entries.filter(s => s.variant === "before")) {
      const after = data.entries.find(s => s.variant === "after" && s.round === before.round);
      data.payloads[before.payload].rows.forEach((s, i) => {
        const current = data.payloads[after.payload].rows[i].verdict;
        if (s.verdict === "FAIL" && current === "PASS") fixed++;
        if (s.verdict === "PASS" && current === "FAIL") regressed++;
      });
    }
    $("subtitle").textContent = "相同场景下修复 " + fixed + " 项，新增失败 " + regressed +
      " 项。统计涵盖两个版本。";
  } else {
    const caption = variants.length > 1 ? "固件对照" : payload(variant).label;
    $("title").textContent = caption + " · " +
      names[data.exit === 2 ? "BLOCKED" : data.exit === 1 ? "FAIL" : "PASS"];
    $("subtitle").textContent = variants.length + " 个版本 × " + data.rounds + " 轮 × " + data.steps +
      " 项场景。结果来自裸机固件、I²C 读写记录和" + (data.signals ? "周期变量快照。" : "串口响应。");
  }
  const statBoxes = Object.keys(totals).map(key => {
    const box = element("div", undefined, "stat");
    box.append(element("strong", totals[key], key.toLowerCase()), element("small", "场景" + names[key]));
    return box;
  });
  $("stats").replaceChildren(...statBoxes);
  for (let n = 1; n <= data.rounds; n++) $("round").add(new Option("第 " + n + " 轮", n));
  $("roundLabel").hidden = data.rounds < 2;
  $("round").onchange = e => {
    round = Number(e.target.value);
    drawMatrix();
    drawSample();
  };
  $("batchStats").textContent = "总用时 " + data.seconds.toFixed(1) + " 秒 · " + data.jobs + " 并发";
  $("version").textContent = data.renode + "  /  " + data.compiler;
  $("time").textContent = data.created_utc.replace("T", " ").replace("+00:00", " UTC");
  drawChanges();
}

function drawMatrix() {
  const issues = variants.reduce((count,key) =>
    count + payload(key).rows.filter(row => row.verdict !== "PASS").length, 0);
  $("nextIssue").hidden = !issues;
  $("nextIssue").textContent = "定位异常 (" + issues + ") ↓";
  const table = $("matrix");
  table.style.minWidth = (230 + 46 * scenario.length) + "px";
  table.setAttribute("aria-label", "第 " + round + " 轮固件逐项结果");
  const head = element("thead");
  const header = element("tr");
  header.append(element("th", swap ? "传感器" : "固件版本"));
  scenario.forEach((step, i) => {
    const cell = element("th", pad(i + 1));
    if (scenario.length <= 16) {
      const short = {absent:"写 NACK",busy:"读 NACK",max_delay:"延时",sensor_busy:"忙态",
                     temp_crc:"T CRC",rh_crc:"H CRC",crc:"CRC",frame:"回放"};
      cell.append(element("small",short[step.fault] || step.temp + "°"));
    }
    cell.title = step.name;
    header.append(cell);
  });
  header.append(element("th", "通过项"));
  head.append(header);
  const body = element("tbody");
  for (const key of variants) {
    const item = payload(key);
    const tr = element("tr");
    tr.dataset.variant = key;
    tr.append(element("th", item.label));
    item.rows.forEach((s, i) => {
      const td = element("td");
      const button = element("button", marks[s.verdict], "cell " + s.verdict.toLowerCase());
      button.dataset.key = key + "-" + i;
      button.title = [item.label, pad(i + 1), s.name, names[s.verdict]].join(" · ");
      button.setAttribute("aria-label", button.title);
      button.onclick = () => focusCell(key,i,window.innerWidth < 610);
      button.onkeydown = e => {
        const keyIndex = variants.indexOf(key);
        const directions = {ArrowLeft:[keyIndex,i-1],ArrowRight:[keyIndex,i+1],
                            ArrowUp:[keyIndex-1,i],ArrowDown:[keyIndex+1,i]};
        if (!Object.hasOwn(directions,e.key)) return;
        e.preventDefault();
        const [nextKey,nextStep] = directions[e.key];
        if (variants[nextKey] && scenario[nextStep]) {
          focusCell(variants[nextKey],nextStep);
          $("matrix").querySelector('[aria-pressed="true"]').focus({preventScroll:true});
        }
      };
      td.append(button);
      tr.append(td);
    });
    tr.append(element("td", (entryFor(key).counts.PASS || 0) + " / " + scenario.length));
    body.append(tr);
  }
  table.replaceChildren(head, body);
}

function valueBox(label, value, cls) {
  const box = element("div");
  box.append(element("small", label), element("strong", value, cls));
  return box;
}

function resultText(row) {
  const actual = row.observed;
  if (!actual) return "无可用读数";
  if (actual.status !== "OK") return actual.status;
  return number(actual.temp) + " °C";
}

function drawSetup(row) {
  const regs = row.wiring;
  const details = $("setupEvidence");
  details.hidden = !regs;
  if (!regs) return false;
  const checks = [];
  const bit = (name, register, mask) => {
    if (register !== undefined) checks.push([name,register & mask ? "已开启" : "未开启","已开启",!!(register & mask)]);
  };
  if (regs.AHB1ENR !== undefined) {
    bit("GPIOB 时钟",regs.AHB1ENR,2);
    bit("I²C1 时钟",regs.APB1ENR,1 << 21);
    bit("I²C1 PE",regs.CR1,1);
    checks.push(["PB6/PB7 MODER(AF)",(regs.GPIOB_MODER >>> 12) & 15,10,((regs.GPIOB_MODER >>> 12) & 15) === 10]);
    checks.push(["PB6/PB7 AFRL(AF4)",(regs.GPIOB_AFRL >>> 24) & 255,68,((regs.GPIOB_AFRL >>> 24) & 255) === 68]);
    checks.push(["PB6/PB7 OTYPER(开漏位)",regs.GPIOB_OTYPER ?? "缺少记录",192,regs.GPIOB_OTYPER !== undefined && (regs.GPIOB_OTYPER & 192) === 192]);
    for (const [label,actual,expected] of [["CR2.FREQ",regs.FREQ,16],["CCR",regs.CCR,80],["TRISE",regs.TRISE,17]]) {
      checks.push([label,actual ?? "缺少记录",expected,actual === expected]);
    }
  } else {
    bit("GPIOB 时钟",regs.APB2ENR,8);
    bit("I²C1 时钟",regs.APB1ENR,1 << 21);
    bit("I²C1 PE",regs.CR1,1);
    if (regs.GPIOB_CRL !== undefined) {
      for (const pin of [6,7]) {
        const nibble = (regs.GPIOB_CRL >>> (4*pin)) & 15;
        const mode = ["推挽","开漏","复用推挽","复用开漏"][nibble >>> 2];
        checks.push(["PB" + pin,nibble & 3 ? mode : "输入","复用开漏",nibble >= 13]);
      }
    }
    const clock = regs.FREQ;
    for (const [label,actual,expected] of clockMhz === 72 ? [
      ["CR2.FREQ",clock,36], ["CCR",regs.CCR,180], ["TRISE",regs.TRISE,37]
    ] : [
      ["CR2.FREQ",clock,8], ["CCR",regs.CCR,40], ["TRISE",regs.TRISE,9]
    ]) checks.push([label,actual ?? "缺少记录",expected,actual === expected]);
  }
  const list = $("setupRows");
  list.replaceChildren();
  for (const [label,actual,expected,matched] of checks) {
    const line = element("div",undefined,"checkLine");
    line.append(element("span",label),element("span",String(actual),matched ? "pass":"fail"),
                element("span",matched ? "✓" : "预期 " + expected,matched ? "pass":"fail"));
    list.append(line);
  }
  list.append(element("p","取首笔数据访问时的配置和最近一次时序写入。实际频率和波形待实测。","sub"));
  const issue = ["CLOCK_GATE","PIN_MODE","I2C_DISABLED","I2C_CCR","I2C_TRISE","I2C_FREQUENCY",
                 "SETUP_EVIDENCE","CLOCK_PROFILE"].includes(row.code);
  details.open = issue;
  return issue;
}

function drawSample() {
  const entry = entryFor(variant);
  const record = payload(variant);
  const row = record.rows[selected];
  const cls = row.verdict.toLowerCase();
  const plan = selectedPlan();
  const setupIssue = drawSetup(row);
  const key = plan.sensor;
  const signals = data.signalMaps[key] || data.signals;
  const origin = swap ? data.children[key] : data;
  for (const card of $("options").children) {
    card.setAttribute("aria-pressed",String(card.dataset.sensor === key));
  }
  for (const btn of $("matrix").querySelectorAll(".cell")) {
    btn.setAttribute("aria-pressed", String(btn.dataset.key === variant + "-" + selected));
  }
  for (const tr of $("matrix").querySelectorAll("tbody tr")) {
    tr.classList.toggle("activeRow", tr.dataset.variant === variant);
  }
  $("caseName").textContent = record.label + " · " + row.name;
  $("verdict").className = "signal " + cls;
  $("verdict").textContent = marks[row.verdict] + " " + names[row.verdict];
  $("position").textContent = pad(row.index) + " / " + pad(scenario.length);
  $("prev").disabled = selected === 0;
  $("next").disabled = selected === scenario.length - 1;

  const targetTemp = row.reference ? number(row.reference.temp) : row.temp.toFixed(2);
  const targetRh = row.reference ? number(row.reference.rh) : row.rh.toFixed(2);
  const expected = row.expected === "OK" ? targetTemp + " °C" : row.expected;
  const humidity = row.observed?.rh;
  $("stimulus").textContent = (row.raw ? "原始帧反算" : "环境设定") + "  " + row.temp.toFixed(2) +
    " °C  /  " + row.rh.toFixed(2) + " %RH  ·  " + plan.address + "  ·  " + faults[row.fault];
  const temperatureClass = row.code === "HUMIDITY" || setupIssue && resultText(row) === expected ? "pass" : cls;
  const boxes = [valueBox(row.expected === "OK" && row.reference ? "按字节反算温度" : "预期", expected),
                 valueBox("固件返回",resultText(row),temperatureClass)];
  if (row.code === "EARLY_READ" || row.code === "EARLY_NACK") {
    boxes.push(valueBox("等待下限", plan.min_wait_ms + " ms"),
               valueBox("实际间隔", (row.wait_us / 1000).toFixed(3) + " ms", cls));
  } else if (row.expected === "OK" && humidity !== undefined) {
    const humidityClass = row.verdict === "FAIL" && number(humidity) === targetRh ? "pass" : cls;
    boxes.push(valueBox(row.reference ? "按字节反算湿度" : "预期湿度",targetRh + " %RH"),
               valueBox("固件返回",number(humidity) + " %RH",humidityClass));
  }
  $("values").replaceChildren(...boxes);
  $("reason").textContent = row.message;
  const extra = [];
  if (row.raw) extra.push("输入取自串口原始帧，环境值按字节反算。物理精度与总线时序需单独验证。");
  if (row.fault === "max_delay") extra.push("模拟转换需 8.3 ms。窗口内的读请求会得到无应答。");
  if (row.fault === "busy") extra.push("本项要求读地址无应答，实际测量耗时待上板复核。");
  if (key === "sht45" && row.delivered && row.verdict === "PASS" && row.expected === "OK"
      && row.delivered.slice(0, 2) === row.delivered.slice(2, 4)) {
    extra.push("此温度下两个字节相同。换一个高低字节不同的输入，才能检查拼接顺序。");
  }
  if (key === "bme280" && row.reference) {
    extra.push("模型使用合成校准参数，固件按寄存器数据补偿后的读数判定。");
  }
  const causes = (record.hypotheses || []).filter(c => c.matches.some(m => m.step === row.index));
  $("proposal").hidden = !record.proposal || !causes.length;
  if (!$("proposal").hidden) {
    const edit = record.proposal;
    $("editPreview").textContent = edit.file + ":" + edit.line + "\n− " + edit.old + "\n+ " + edit.new;
    $("fix").onclick = () => launch(scenario,["before","after","extra-before","extra-after"],
      {source:location.pathname,variant,sha256:data.images[variant]},"/repair");
  }
  $("diagnostic").hidden = !causes.length;
  $("diagnostic").replaceChildren();
  for (const cause of causes) {
    const heading = element("strong","排查线索 · " + cause.matches.length + " 个样本吻合");
    const paragraph = element("p",cause.explanation);
    $("diagnostic").append(heading,paragraph);
    const locations = (record.locations || []).filter(l => l.causes.includes(cause.hypothesis));
    if (locations.length && !(record.proposal && locations.length === 1)) {
      const details = element("details");
      details.append(element("summary","查看可能相关的代码 (" + locations.length + ")"));
      for (const site of locations) {
        details.append(element("code", site.file + ":" + site.line + "\n" + site.text));
      }
      $("diagnostic").append(details);
    }
  }
  if (row.fault === "sensor_busy") extra.push("状态字第 7 位为 1，旧数据应丢弃。");
  if (row.recovery !== undefined) extra.push(row.recovery ? "前序异常处理正确，本次采样恢复成功" : "恢复尚未得到完整验证");
  if (row.code === "BYTE_ORDER") {
    const f = row.delivered;
    extra.push("读反后为 " + f.slice(2, 4) + " " + f.slice(0, 2));
  }
  if (row.code === "TEMPERATURE" && record.hints.length) extra.push(record.hints[0]);
  $("recovery").textContent = extra.join("  ·  ");
  $("refRow").replaceChildren();
  if (comparison || (variant !== "good" && variants.includes("good"))) {
    const other = comparison ? variants.find(key => key !== variant) : "good";
    const comp = payload(other).rows[selected];
    const result = comp.observed?.status === "OK" && row.code === "HUMIDITY"
      ? number(comp.observed.rh) + " %RH" : resultText(comp);
    const btn = element("button", "查看" + payload(other).label + "同一项  " + result + "  →", "link");
    btn.onclick = () => { variant = other; drawSample(); };
    $("refRow").append(btn);
  }

  const rx = row.rx || [];
  const tx = row.tx || [];
  $("byteDetail").textContent = "";
  const frame = rx.map(([idx, raw, sent]) => {
    const order = row.code === "BYTE_ORDER" && idx <= 2;
    const token = element("button", raw === sent ? byte(sent) : byte(raw) + "→" + byte(sent),
                          "byte" + (order || raw !== sent ? " flag" : ""));
    const probe = row.status_probe && idx === 1;
    const offset = row.status_probe ? 2 : 1;
    token.title = probe ? "独立状态探测" : fields[key][idx - offset] || "附加字节";
    token.setAttribute("aria-label",token.title + " " + token.textContent);
    token.onclick = () => {
      for (const el of $("bytes").children) el.setAttribute("aria-pressed",String(el === token));
      $("byteDetail").textContent = token.title + " · 0x" + byte(sent) + " · " +
        sent.toString(2).padStart(8,"0") + (raw !== sent ? " · 注入前 0x" + byte(raw) : "");
    };
    return token;
  });
  if (!frame.length) frame.push(element("span", "无读取字节", "sub"));
  $("bytes").replaceChildren(...frame);
  const lines = tx.map(([a,b]) => a === b ? byte(a) : byte(a) + "→" + byte(b));
  const timing = row.wait_us === undefined ? "" : " · 等待 " + (row.wait_us / 1000).toFixed(3) + " ms";
  $("bus").textContent = "写寄存器  " + (lines.join("  ") || "—") + timing;
  $("evidenceTitle").textContent = signals ? "寄存器与内存证据" : "寄存器与串口证据";
  if (signals) {
    const m = row.memory;
    $("serial").textContent = m ? "SRAM  #" + m.sequence + " · status=" + m.status +
      "\n" + signals.temp + " = " + m.temp + "\n" + signals.rh + " = " + m.rh :
      "SRAM  ·  缺少完整快照";
    if (m && row.observed && row.observed.status !== "OK") {
      $("serial").textContent += "\n本次状态为 " + row.observed.status + "，温湿度变量可能保留上次读数。";
    }
  } else {
    $("serial").textContent = row.uart || "UART  ·  无输出";
  }
  $("bootDetails").hidden = !record.startup;
  $("bootTrace").textContent = record.startup ? [
    "发送  " + record.startup.tx.map(([,v]) => byte(v)).join(" "),
    "接收  " + record.startup.rx.map(([, ,v]) => byte(v)).join(" "),
    ...Object.entries(record.startup.calibration || {}).map(([k,v]) => "dig_" + k.toUpperCase() + "  " + v),
  ].join("\n") : "";
  $("trace").textContent = [
    "场景   " + row.name + " · " + faults[row.fault],
    "输入   " + row.temp + " °C / " + row.rh + " %RH",
    "启动   " + (record.boot || "无输出"),
    ...Object.entries(row.wiring || {}).map(([k,v]) => "配置   " + k + "  0x" + v.toString(16).toUpperCase()),
    ...Object.entries(record.signals?.fields || {}).map(([k,f]) =>
      "变量   " + f.name + "  0x" + f.address.toString(16) + "  " + f.bytes + " B  " + (row.memory?.[k] ?? "—")),
    "判定   " + row.code,
    ...tx.map(([a,b,t]) => "写入   " + t + " µs  " + byte(a) + " → " + byte(b)),
    ...rx.map(([i,a,b]) => "读取   " + pad(i) + "   " + byte(a) + " → " + byte(b)),
    "源帧   " + bytes(row.original),
    "送达   " + bytes(row.delivered),
    "记录   " + (swap ? variant + "/" + origin.variant : variant) + "/r" + pad(round) + "/evidence.json",
  ].join("\n");
  $("warnings").textContent = record.warnings.join("\n") || "本次未记录额外提示。";
  $("meta").textContent = [
    "时钟配置  " + clockLabel,
    "固件 SHA-256  " + data.images[variant],
    "场景 SHA-256  " + data.scenario_sha256,
    "板卡 SHA-256  " + origin.board_sha256,
    "脚本 SHA-256  " + (origin.experiment_sha256 || "旧批次"),
    ...(origin.model_sha256 ? ["模型 SHA-256  " + origin.model_sha256] : []),
    "仿真进程  " + entry.process.pid + " · exit " + entry.process.exit + " · " + entry.process.seconds + " s"
  ].join("\n");
  $("bounds").replaceChildren(
    element("p",plan.part + " · " + plan.reference + " · " + plan.command),
    element("p",limits[key]),
    element("p","总线记录来自模拟器数据寄存器，虚拟时钟记录寄存器访问间隔。地址无应答由重定向至空地址触发。"),
    element("p","待实测或未覆盖 · " + plan.pending.join("、")));
  if (signals) $("bounds").append(element("p","启动窗口 " + signals.boot_ms +
    " ms，采样窗口 " + signals.period_ms + " ms。每个窗口需恰好完成一次采样。原始字节取自总线，固件输出取自 SRAM。"));
  $("saveEvidence").onclick = () => saveJSON({
    run:data.run,round,variant,part:plan.part,address:plan.address,firmware:data.images[variant],
    scenario:data.scenario_sha256,board:origin.board_sha256,process:entry.process,
    startup:record.startup,signals:record.signals,sample:row,warnings:record.warnings
  }, key + "-" + variant + "-" + pad(row.index) + ".json");
}

function move(delta) {
  const next = selected + delta;
  if (next < 0 || next >= scenario.length) return;
  focusCell(variant,next);
}

function saveJSON(value,filename) {
  downloadFile(JSON.stringify(value, null, 2) + "\n",filename,"application/json");
}

function downloadFile(value,filename,mime) {
  const blob = new Blob([value], {type:mime});
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
}

function exportSteps(list) {
  saveJSON(list, (swap ? "swap" : sensorKey) + "-scenario.json");
}

function addRow(step) {
  const line = element("div", undefined, "editRow");
  if (step.raw) line.dataset.raw = step.raw;
  if (step.trim) line.dataset.trim = step.trim;
  for (const [field, title] of [["name","名称"],["temp","温度 °C"],["rh","湿度 %"],["fault","条件"]]) {
    const label = element("label",title);
    const control = element(field === "fault" ? "select" : "input");
    control.name = field;
    if (field === "fault") {
      for (const [value, text] of Object.entries(faults)) {
        if (value !== "frame" || step.raw) control.add(new Option(text,value));
      }
    } else if (field === "name") {
      control.maxLength = 60;
      control.pattern = ".*\\S.*";
    } else {
      control.type = "number";
      control.min = field === "temp" ? (step.raw ? rawLimits[sensorKey][0] : -40) : 0;
      control.max = field === "temp" ? (step.raw ? rawLimits[sensorKey][1] : maxTemp) : 100;
      control.step = "0.01";
    }
    control.value = step[field];
    if (step.raw && field !== "name") {
      control.disabled = true;
      control.title = bytes(step.raw);
    }
    control.required = true;
    label.append(control);
    line.append(label);
  }
  const remove = element("button","×","link");
  remove.type = "button";
  remove.setAttribute("aria-label", "移除样本 " + step.name);
  remove.onclick = () => {
    if ($("steps").children.length > 1) line.remove();
    $("preset").value = "edited";
    syncRowButtons();
  };
  line.append(remove);
  if (step.raw) line.append(element("small", "原始帧  " + bytes(step.raw), "captured"));
  $("steps").append(line);
  syncRowButtons();
}

function syncRowButtons() {
  const count = $("steps").children.length;
  for (const btn of $("steps").querySelectorAll("button")) btn.disabled = count <= 1;
  $("add").disabled = count >= 64 || !!$("steps").querySelector("[data-trim]");
}

function loadSteps(list, source) {
  $("steps").replaceChildren();
  list.forEach(addRow);
  $("preset").value = source;
  $("progress").textContent = "";
}

function restore() {
  loadSteps(scenario, "original");
}

$("preset").onchange = () => {
  const key = $("preset").value;
  if (key === "original") restore();
  else loadSteps(data.presets[key], key);
};
$("steps").oninput = () => { $("preset").value = "edited"; };
$("import").onclick = () => $("file").click();
$("file").onchange = async () => {
  const file = $("file").files[0];
  if (!file) return;
  try {
    if (file.size > 65536) throw new Error("场景文件最大 64 KiB。");
    const list = JSON.parse(await file.text());
    if (!Array.isArray(list) || !list.length || list.length > 64) {
      throw new Error("场景需要 1–64 个样本。");
    }
    for (const [i, step] of list.entries()) {
      const captured = step?.fault === "frame";
      const needsTrim = sensorKey === "bme280" && captured;
      const [min,max] = captured ? rawLimits[sensorKey] : [-40,maxTemp];
      if (!step || typeof step.name !== "string" || !step.name.trim() || step.name.length > 60 ||
          !Number.isFinite(step.temp) || step.temp < min || step.temp > max ||
          !Number.isFinite(step.rh) || step.rh < 0 || step.rh > 100 ||
          [step.temp,step.rh].some(n => Math.abs(n*100-Math.round(n*100)) > 1e-8) ||
          (captured ? swap || typeof step.raw !== "string" || step.raw.length !== selectedPlan().frame_bytes*2 ||
                      !/^[0-9a-f]+$/i.test(step.raw) : "raw" in step) ||
          (needsTrim ? typeof step.trim !== "string" || !/^[0-9a-f]{66}$/i.test(step.trim) : "trim" in step) ||
          Object.keys(step).some(k => !["name", "temp", "rh", "fault", "raw","trim"].includes(k)) ||
          ("fault" in step && (typeof step.fault !== "string" || !Object.hasOwn(faults, step.fault)))) {
        throw new Error("请核对第 " + (i + 1) + " 个样本的名称、数值范围和条件。");
      }
      if (!("fault" in step)) step.fault = "none";
    }
    if (new Set(list.map(s => s.trim?.toLowerCase())).size > 1) {
      throw new Error("BME280 每次回放需使用同一组校准参数。");
    }
    loadSteps(list, "edited");
  } catch (error) {
    $("progress").textContent = error.message;
  } finally {
    $("file").value = "";
  }
};

$("prev").onclick = () => move(-1);
$("next").onclick = () => move(1);
$("nextIssue").onclick = showNextIssue;
$("download").onclick = () => exportSteps(scenario);
$("openInfo").onclick = () => {
  $("scope").querySelector("details").open = true;
  $("scope").scrollIntoView({block: "start"});
};
$("openDocs").onclick = () => { $("docsDialog").showModal(); };
$("closeDocs").onclick = () => $("docsDialog").close();
$("closeDocsBottom").onclick = () => $("docsDialog").close();
function showCompare() {
  $("compareLabel").hidden = !comparison && (!variants.includes("good") || $("target").value === "good");
  $("compareText").textContent = comparison ? "同时跑另一个版本" : "同时跑参考固件";
}
const checkResult = $("selectionResult");
$("preflight").onclick = () => {
  const plan = selectedPlan();
  $("selectionTitle").textContent = plan.part + " 选型预检";
  $("selectionPart").textContent = "I²C1 · " + plan.address + " · 100 kHz · " + plan.command;
  $("selectionBasis").textContent = plan.reference + "。请核对上拉电平、总线竞争及测量精度。";
  if (!$("selection").dataset.initialized) {
    $("delay").value = plan.delay_ms;
    $("selection").dataset.initialized = "yes";
  }
  $("selection").showModal();
};
$("closeSelection").onclick = () => $("selection").close();
$("selectionForm").oninput = () => checkResult.replaceChildren();
$("conflict").onclick = () => {
  $("occupied").value = "0x3C, " + selectedPlan().address;
  $("vdd").value = "6";
  $("delay").value = "2";
  $("period").value = "8";
  checkResult.replaceChildren();
};
$("selectionForm").onsubmit = async event => {
  event.preventDefault();
  const occupied = $("occupied").value.split(/[,，\s]+/).filter(Boolean);
  if (!occupied.every(text => /^0x[0-9a-f]{1,2}$/i.test(text) && Number(text) >= 8 && Number(text) <= 119)) {
    checkResult.textContent = "请输入 0x08 到 0x77 之间的 7 位地址，多个地址用逗号分隔。";
    return;
  }
  const body = {
    occupied: occupied.map((address, n) => "模块 " + (n + 1) + "=" + address),
    vdd: $("vdd").valueAsNumber, period_ms: $("period").valueAsNumber, wait_ms: $("delay").valueAsNumber,
    sensor: selectedPlan().sensor, address: Number(selectedPlan().address)
  };
  try {
    const response = await fetch("/preflight", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    checkResult.replaceChildren();
    const line = (ok, text) => checkResult.append(element("div", (ok ? "✓ " : "× ") + text, ok ? "pass" : "fail"));
    if (!result.conflicts.length) line(true, "所列地址可区分。");
    for (const conflict of result.conflicts) {
      line(false, conflict.devices.join(" 与 ") + " 的地址都是 " + conflict.address + "。请核对可选地址或分配独立总线。");
    }
    for (const rule of result.constraints) {
      const description = {
        sensor_vdd_v: "芯片供电 " + rule.value + " V，工作范围 " + rule.min + " 至 " + rule.max + " V。",
        measurement_wait_ms: "固定等待 " + rule.value + " ms。按最长测量时间，至少预留 " + rule.min + " ms。",
        period_ms: "目标周期 " + rule.value + " ms。计入 " + result.bus_clocks +
          " 个 SCL 时钟，周期应大于 " + rule.exclusive_min + " ms，另留系统余量。"
      };
      line(rule.result === "PASS", description[rule.field]);
    }
    for (const note of result.notes) checkResult.append(element("p",note));
  } catch (error) {
    checkResult.textContent = error.message;
  }
};
$("target").onchange = showCompare;
for (const name of Object.keys(data.presets)) {
  $("preset").add(new Option(presetNames[name],name));
}
const manual = new Option("手动编辑","edited");
manual.disabled = true;
$("preset").add(manual);
function openEditor(jump) {
  if (running || invalidBus) return;
  const command = swap ? "swap --scenario swap-scenario.json" : data.signals ?
    "replay <原实验目录> --scenario " + sensorKey + "-scenario.json" :
    "run --sensor " + sensorKey + " --address " + selectedPlan().address + " --scenario " + sensorKey + "-scenario.json";
  const mcuArg = mcuKey !== "stm32f103" ? " --mcu " + mcuKey : "";
  $("editHint").textContent = data.live ? (swap ? "每个候选器件都使用相同输入，结果另存为新实验。" :
    "重新运行已加载的固件，结果另存为新实验。") : "导出后运行  python lab.py " + command + mcuArg;
  $("mode").hidden = !data.live || swap;
  $("clockLabel").hidden = !data.live || swap;
  $("mcuLabel").hidden = !data.live || swap;
  $("clockSelect").value = String(clockMhz);
  $("mcuSelect").value = mcuKey;
  const updateRunHint = () => {
    const chosenMcu = $("mcuSelect").value;
    if (chosenMcu !== "stm32f103") {
      $("clockSelect").value = "8";
      $("clockSelect").disabled = true;
      $("editHint").textContent = chosenMcu === mcuKey ? "在 STM32F4 板上重跑已加载固件（固定 16 MHz HSI），结果另存为新实验。" :
        "切到 STM32F4 profile（固定 16 MHz HSI）将按 F4 板级源码重新编译所选内置变体（约几十秒），结果另存为新实验。";
      return;
    }
    $("clockSelect").disabled = false;
    const chosen = Number($("clockSelect").value);
    if (chosenMcu !== mcuKey) {
      $("editHint").textContent = "切回 STM32F103C8 将按 F103 板级源码与所选时钟重新编译内置版本，结果另存为新实验。";
    } else {
      $("editHint").textContent = chosen === clockMhz ? "重新运行已加载的固件，结果另存为新实验。" :
        "切换为 " + chosen + " MHz 将从内置源码或已核对的工程源码快照重新编译所选固件（外部预编译 ELF 不支持，约需数十秒）。";
    }
  };
  $("clockSelect").onchange = updateRunHint;
  $("mcuSelect").onchange = updateRunHint;
  updateRunHint();
  $("target").replaceChildren(...variants.map(key => new Option(payload(key).label, key)));
  $("target").value = variant;
  showCompare();
  $("rerun").hidden = !data.live;
  if (!$("steps").children.length) restore();
  $("editor").showModal();
  if (jump) {
    const line = $("steps").children[selected];
    if (line) {
      const field = line.querySelector('input[name="temp"]:enabled') || line.querySelector("input");
      field.focus();
      field.select();
      field.scrollIntoView({block:"center"});
    }
  }
}
$("edit").onclick = () => openEditor(false);
$("editSample").onclick = () => openEditor(true);
$("quick").onclick = () => {
  const targets = swap || comparison ? variants : [variant];
  if (!swap && !comparison && variant !== "good" && variants.includes("good")) targets.push("good");
  launch(scenario,targets);
};
$("close").onclick = () => $("editor").close();
$("restore").onclick = restore;
$("add").onclick = () => {
  $("preset").value = "edited";
  addRow({name: "新增样本", temp:25, rh:50, fault:"none"});
  $("steps").lastElementChild.querySelector("input").focus();
};
$("editorForm").onsubmit = async event => {
  event.preventDefault();
  const edited = [...$("steps").children].map(line => {
    const step = {};
    for (const field of line.querySelectorAll("input,select")) {
      step[field.name] = field.type === "number" ? field.valueAsNumber : field.value.trim();
    }
    if (line.dataset.raw) step.raw = line.dataset.raw;
    if (line.dataset.trim) step.trim = line.dataset.trim;
    return step;
  });
  if (!data.live || event.submitter !== $("rerun")) {
    exportSteps(edited);
    return;
  }
  const pair = !swap && !$("compareLabel").hidden && $("compare").checked;
  const targets = swap ? variants : pair && comparison ? ["before","after"] : [$("target").value];
  if (pair && !comparison) targets.push("good");
  const chosenClock = Number($("clockSelect").value);
  const chosenMcu = $("mcuSelect").value;
  await launch(edited,targets,null,null,chosenClock !== clockMhz && chosenMcu === "stm32f103" ? chosenClock : null,
               chosenMcu !== mcuKey ? chosenMcu : null);
};

async function launch(steps,targets,driverRequest=null,endpoint=null,clock=null,mcu=null) {
  if (running || invalidBus) return;
  running = true;
  const start = Date.now();
  const body = driverRequest || {steps, variants:targets,source:location.pathname};
  if (clock !== null && !driverRequest) body.clock = clock;
  if (mcu !== null && !driverRequest) body.mcu = mcu;
  if (swap && !driverRequest) body.conditions = staged;
  const controls = ["quick","edit","rerun","editSample","restore","save","add","import","openDriver","fix"];
  for (const id of controls) $(id).disabled = true;
  const fields = document.querySelectorAll(
    "#constraints input:enabled, #constraints select:enabled, #editor select:enabled, #editor input:enabled, .editRow button:enabled, #driverForm select:enabled, #driverForm button:enabled");
  for (const input of fields) input.disabled = true;
  $("resetBus").disabled = true;
  $("runState").hidden = false;
  $("runState").classList.remove("fail");
  function status(text) {
    $("runState").textContent = text;
    $("progress").textContent = text;
    if (endpoint === "/repair") $("fixStatus").textContent = text;
    else if (driverRequest) $("inputStatus").textContent = text;
  }
  let detail = endpoint === "/repair" ? "准备副本，原输入和额外输入各运行两份固件" :
    "准备 " + targets.length + " 个固件、每个 " + steps.length + " 项输入";
  let polling = false;
  status(detail);
  const interval = setInterval(async () => {
    const elapsed = Math.floor((Date.now() - start) / 1000);
    status(detail + " · 已用 " + elapsed + " 秒");
    if (polling) return;
    polling = true;
    try {
      const response = await fetch("/progress");
      const state = await response.json();
      if (state.total) {
        detail = "已完成 " + state.finished + " / " + state.total +
          " · " + (state.running.length ? "仿真中 " + state.running.join("、") : "构建与复核中");
      }
    } catch { /* The run response reports errors even if polling fails. */ }
    finally { polling = false; }
  },1000);
  try {
    const response = await fetch(endpoint || (driverRequest ? "/project" : "/run"), {
      method: "POST", headers: {"Content-Type":"application/json"},
      body: JSON.stringify(body)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    status("证据复核完成，正在打开结果…");
    window.location.assign(result.page);
  } catch (error) {
    $("runState").classList.add("fail");
    if (endpoint === "/repair") $("fixStatus").classList.add("fail");
    else if (driverRequest) $("inputStatus").classList.add("fail");
    status(error.message === "Failed to fetch" ? "连接中断，请确认本地实验台仍在运行。" : error.message);
  } finally {
    clearInterval(interval);
    running = false;
    for (const id of controls) $(id).disabled = false;
    for (const input of fields) input.disabled = false;
    $("resetBus").disabled = false;
    syncRowButtons();
  }
}
summary();
drawMatrix();
drawSample();
