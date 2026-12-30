"use strict";

(() => {
  const selector = $("inputKind");
  const hint = $("inputHint");
  const file = $("sourceFile");
  const directory = $("sourceDirectory");
  const dialog = $("inputDialog");
  const status = $("inputStatus");
  const action = $("inputMode");
  let sourceFiles = [];
  let checked = null;
  let generation = 0;
  let checking = false;
  let signals = null;

  function clearPlan() {
    generation++;
    checked = null;
    status.textContent = "";
    status.classList.remove("fail");
    $("plan").hidden = true;
    $("inputModeLabel").hidden = true;
    $("inputScope").textContent = "";
    $("runInput").disabled = true;
  }

  function showError(text) {
    status.textContent = text;
    status.classList.add("fail");
  }

  function prepareSource() {
    clearPlan();
    sourceFiles = [];
    const kind = selector.value;
    const project = kind === "project";
    const local = ["connected","bosch","sensirion","libdriver"].includes(kind);
    $("fileControls").hidden = local;
    $("fileSummary").textContent = "";
    $("elfSensorLabel").hidden = kind !== "elf";
    $("observation").hidden = kind !== "elf";
    $("memoryFields").hidden = true;
    $("memoryMode").checked = false;
    $("signalsFile").value = "";
    $("memoryNames").textContent = "";
    signals = null;
    $("elfSensor").value = selectedPlan().sensor;
    $("inputAddress").value = String(data.conditions?.addresses.bme280 || data.address || 118);
    if (!$("inputAddress").value) $("inputAddress").value = "118";
    const sensor = kind === "connected" ? data.connected?.sensor : kind === "bosch" ? "bme280" :
                   kind === "elf" ? $("elfSensor").value : null;
    $("inputAddressLabel").hidden = sensor !== "bme280";
    $("pickSource").textContent = project ? "选择目录" : "选择文件";
    file.accept = kind === "driver" ? ".c" : ".elf,.axf";
    file.value = "";
    directory.value = "";
    $("checkInput").disabled = !local;
    $("runInput").textContent = kind === "elf" ? "运行固件" : "编译并运行";
    const explanations = {
      connected: "每次运行从已连接目录读取源码。保存代码后，重新检查输入即可复测。",
      project: "选择包含 openmcu.json 或受支持的上游驱动目录。只读入源码、头文件、配置与许可，最多 512 个文件、6 MiB。",
      driver: "选择实现 sht45_decode 的 C 文件。启动、总线读写和串口由实验台提供。",
      elf: "使用 STM32F103C8、8 MHz，默认读取串口。若固件周期采样，可以用变量配置文件观察 SRAM。"
    };
    hint.textContent = explanations[kind] || "从随包源码构建 Cortex-M3 固件，查看完整 I²C 读写和串口响应。";
  }

  function setFiles(list) {
    clearPlan();
    const isDirectory = selector.value === "project";
    sourceFiles = [];
    let total = 0;
    for (const item of list) {
      const parts = isDirectory ? item.webkitRelativePath.split("/").slice(1) : [item.name];
      if (!parts.length || parts.some(s => s.startsWith(".") || ["node_modules","runs","demo"].includes(s))) continue;
      if (isDirectory && !/(\.(c|h|inc|ioc|uvprojx?)|^openmcu\.json|^license|^platformio\.ini)$/i.test(item.name)) continue;
      sourceFiles.push({name:parts.join("/"),file:item});
      total += item.size;
    }
    $("fileSummary").textContent = isDirectory ? sourceFiles.length + " 个输入文件 · " +
      Math.ceil(total/1024) + " KiB" : sourceFiles[0]?.name || "";
    const tooBig = total > 6 * 1024 * 1024 || sourceFiles.length > 512;
    $("checkInput").disabled = tooBig || !sourceFiles.length;
    if (tooBig) showError("输入过多，请直接选择传感器驱动所在的子目录。");
    else if (!sourceFiles.length) showError("目录中没有可识别的输入文件。");
  }

  async function encode(item) {
    const bytes = new Uint8Array(await item.file.arrayBuffer());
    let binary = "";
    for (let offset = 0; offset < bytes.length; offset += 16384) {
      binary += String.fromCharCode(...bytes.subarray(offset, offset+16384));
    }
    return {name:item.name,data:btoa(binary)};
  }

  function explainMode() {
    if (!checked) return;
    const plan = checked.plan;
    const label = {
      suite: "使用器件专属的 " + plan.steps.length + " 项场景。结果写入新的实验目录。",
      swap: "沿用报告中保存的总线条件和 " + data.steps + " 项原始输入，替换 " + plan.part + " 驱动，其余候选复用原固件。",
      retest: "沿用已保存的 " + data.steps + " 项输入，同时运行原固件和当前代码，列出修复及新增失败。"
    };
    $("inputScope").textContent = label[action.value];
  }

  function displayPlan(plan) {
    $("plan").hidden = false;
    $("planTitle").textContent = plan.part + " · " + plan.address + " · I²C1";
    $("planDetails").textContent = plan.target;
    const files = plan.project?.sources || [plan.file];
    $("planFiles").replaceChildren(...files.map(name => element("span",name)));
    $("planCoverage").textContent = "检查 " + plan.covers.join("、");
    $("planLimits").textContent = "待确认 " + plan.pending.join("、");
    $("planTargets").replaceChildren();
    for (const config of plan.configurations || []) {
      for (const t of config.targets) {
        const description = t.conflicts.length ? t.conflicts.join("，") : t.unconfirmed.length ?
          "待确认 " + t.unconfirmed.join("、") : "已列出的参数相符";
        $("planTargets").append(element("p",config.file + " · " + (t.mcu || t.name) + " · " + description));
      }
    }
    if ($("planTargets").childElementCount) {
      $("planTargets").append(element("strong","本次在 STM32F103C8 参考板上编译所选驱动。"));
    }
    if (plan.signals) {
      $("planDetails").textContent = "STM32F103C8 · SRAM · 启动 " + plan.signals.boot_ms +
        " ms · 周期 " + plan.signals.period_ms + " ms";
      for (const f of Object.values(plan.fields)) {
        $("planFiles").append(element("span",f.name + " · 0x" + f.address.toString(16)));
      }
    }
    const match = data.plans[plan.sensor]?.address === plan.address;
    action.replaceChildren(new Option("运行器件专属测试","suite"));
    if (match) {
      if (swap && plan.kind !== "driver") action.add(new Option("代入本次换型实验","swap"));
      const target = swap ? plan.part : payload(variant).label;
      const current = data.signalMaps[plan.sensor] || data.signals;
      if (mapsMatch(plan.signals,current)) {
        action.add(new Option("与「" + target + "」同条件复测","retest"));
      }
    }
    $("inputModeLabel").hidden = false;
    $("inputAddressLabel").hidden = plan.sensor !== "bme280";
    $("runInput").disabled = false;
    explainMode();
  }

  function mapsMatch(a,b) {
    if (!a || !b) return a === b;
    const same = (left,right) => Object.keys(left).length === Object.keys(right).length &&
      Object.keys(left).every(key => left[key] === right[key]);
    const {codes:codesA,...restA} = a;
    const {codes:codesB,...restB} = b;
    return same(restA,restB) && same(codesA,codesB);
  }

  async function inspect() {
    if (checking || running) return;
    clearPlan();
    checking = true;
    const requestId = generation;
    $("checkInput").disabled = true;
    status.textContent = "检查文件和器件协议…";
    try {
      const input = {kind:selector.value};
      if (selector.value === "elf") input.sensor = $("elfSensor").value;
      if (selector.value === "elf" && $("memoryMode").checked) {
        if (!signals) throw new Error("请先选择变量配置文件或填入示例。");
        input.signals = signals;
      }
      if (!$("inputAddressLabel").hidden) input.address = Number($("inputAddress").value);
      if (sourceFiles.length) input.files = await Promise.all(sourceFiles.map(encode));
      if (generation !== requestId) return;
      const response = await fetch("/inspect", {
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(input)
      });
      const plan = await response.json();
      if (generation !== requestId) return;
      if (!response.ok) throw new Error(plan.error);
      if (plan.sensor === "bme280" && !input.address) {
        input.address = Number(plan.address);
        $("inputAddress").value = String(input.address);
      }
      checked = {input,plan};
      status.textContent = "";
      displayPlan(plan);
    } catch (e) {
      if (generation === requestId) showError(e.message);
    } finally {
      checking = false;
      if (generation === requestId) $("checkInput").disabled = false;
    }
  }

  $("openDriver").hidden = false;
  if (data.connected) {
    selector.options[0].hidden = false;
    selector.options[0].textContent = "已连接 · " + data.connected.name;
    selector.value = "connected";
    $("openDriver").textContent = "我的工程";
  }
  $("openDriver").onclick = () => {
    prepareSource();
    dialog.showModal();
    if (selector.value === "connected") inspect();
  };
  $("closeInput").onclick = () => dialog.close();
  selector.onchange = prepareSource;
  $("elfSensor").onchange = () => {
    clearPlan();
    $("inputAddressLabel").hidden = $("elfSensor").value !== "bme280";
    $("checkInput").disabled = !sourceFiles.length;
  };
  $("memoryMode").onchange = () => {
    clearPlan();
    $("memoryFields").hidden = !$("memoryMode").checked;
    $("checkInput").disabled = !sourceFiles.length;
  };
  $("exampleSignals").onclick = () => {
    clearPlan();
    const aht = $("elfSensor").value === "aht20";
    signals = {boot_ms:aht ? 120 : 10, period_ms:aht ? 130 : 40,
      sequence:"samples_completed", temp:"room_temperature", rh:"room_humidity",
      status:"sample_status", codes:{OK:0,BUS_ERROR:1,CRC_ERROR:2,BUSY:3}};
    $("signalsFile").value = "";
    $("memoryNames").textContent = "samples_completed · sample_status · room_temperature · room_humidity";
  };
  $("signalsFile").onchange = async () => {
    clearPlan();
    signals = null;
    $("memoryNames").textContent = "";
    const input = $("signalsFile").files[0];
    if (!input) return;
    try {
      if (input.size > 8192) throw new Error("配置文件最大 8 KiB。");
      signals = JSON.parse(await input.text());
      $("memoryNames").textContent = "已选择 " + input.name;
    } catch (e) { showError(e.message); }
  };
  $("inputAddress").onchange = () => {
    clearPlan();
    $("checkInput").disabled = false;
  };
  $("pickSource").onclick = () => {
    const control = selector.value === "project" ? directory : file;
    control.value = "";
    control.click();
  };
  file.onchange = directory.onchange = e => setFiles(e.target.files);
  $("checkInput").onclick = inspect;
  action.onchange = explainMode;
  $("driverForm").onsubmit = async e => {
    e.preventDefault();
    if (!checked || running) return;
    status.classList.remove("fail");
    const mode = action.value;
    const steps = mode === "suite" ? checked.plan.steps : scenario;
    const targets = mode === "swap" ? variants : mode === "suite" ? ["project"] : ["before","after"];
    await launch(steps,targets,{...checked,mode,source:location.pathname,variant});
  };
})();
