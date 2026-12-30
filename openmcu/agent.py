"""Optional stdio MCP bindings. Only named examples or explicitly selected images run."""

import re
from typing import Any, Literal

from .bench import check_bus, compare_bus
from .devices import SENSORS, SHT45, device
from .diagnosis import diagnose
from .experiment import check_run, create_run, load_json, run_batch
from .profiles import profile as mcu_profile_by_key
from .project import test_plan
from .report import evidence_path, render
from .repair import try_repair
from .retest import comparison_counts, retest
from .scenarios import ROOT, parse_steps, read_steps
from .swap import SWAP_SCENARIO, conditions, run_swap, select_sensors

EXPERIMENTS = ROOT / "runs" / "agent"
Firmware = Literal["good", "swapped", "stuck", "early", "skip_crc", "silent",
                   "cube", "sensirion", "external", "project", "scale", "overflow", "ignore_busy",
                   "push_pull", "no_clock", "divider", "rise", "clock_values"]
Scenario = Literal["sht45", "aht20", "bme280", "swap", "recovery", "timing"]
Part = Literal["sht45", "aht20", "bme280"]
Clock = Literal[8, 72]
Mcu = Literal["stm32f103", "stm32f407"]


def experiment_folder(run):
    if not re.fullmatch(r"[a-z0-9_-]{1,100}", run):
        raise ValueError("Invalid run ID")
    directory = (EXPERIMENTS / run).resolve()
    if directory.parent != EXPERIMENTS.resolve():
        raise ValueError("Unknown experiment")
    return directory


def start(elf=None, *, sensor=SHT45, address=None, project=None, signals=None):
    try:
        from mcp.server.mcpserver import MCPServer
    except ImportError as error:
        raise RuntimeError('MCP 接口需要可选依赖 mcp>=2.3,<3；请先执行 pip install -r requirements-mcp.txt') from error

    server = MCPServer(
        name="OpenMCU Lab", version="0.2.0", log_level="WARNING",
        instructions="STM32F103C8 / SHT45, AHT20 and BME280. Keep BLOCKED distinct from FAIL. "
                     "Inspect the first failing step before suggesting a firmware fix.",
    )

    def selected(part):
        target = device(part) if part else sensor
        return target, target.address(address if target == sensor else None)

    def require_input(firmware, target):
        if firmware == "external" and (elf is None or target != sensor):
            raise ValueError("Use the sensor and --elf supplied at MCP startup")
        if firmware == "project" and (project is None or project.sensor != target):
            raise ValueError("Use the sensor and --project supplied at MCP startup")

    @server.tool()
    def preflight(occupied: list[str], vdd: float | None = None,
                  period_ms: float | None = None, wait_ms: float | None = None,
                  part: Part | None = None) -> dict[str, Any]:
        """Check 7-bit addresses (e.g. ["OLED=0x3c"]), sensor pin VDD and timing bounds."""
        target, addr = selected(part)
        return check_bus(occupied, vdd, period_ms, wait_ms, sensor=target, address=addr)

    @server.tool()
    def describe_lab(part: Part | None = None, clock: Clock = 8) -> dict[str, Any]:
        """List available scenarios, stimuli, limitations and the UART contract.
        clock=72 describes the 8 MHz HSE x9 profile with PCLK1 at 36 MHz."""
        target, addr = selected(part)
        plan = test_plan(target, addr, project if target == sensor else None, clock)
        presets = [target.key, "swap"]
        if target == SHT45:
            presets.extend(["recovery", "timing"])
        return {
            "target": f"STM32F103C8, I2C1, {target.part} {addr:#x}, {target.command}",
            "clock_mhz": clock, "pclk1_mhz": plan["pclk1_mhz"],
            "provided_elf": elf is not None and target == sensor, "sensors": list(SENSORS),
            "provided_signals": signals if target == sensor else None,
            "plan": plan,
            "scenarios": {name: [step.record() for step in read_steps(ROOT / "scenarios" / (name + ".json"))]
                          for name in presets},
            "uart": f"USART1 READY, request R, SAMPLE <{2 * target.frame_bytes} hex digits> "
                    "OK <C x100> <RH x100> or BUS_ERROR. See plan for CRC and BUSY support.",
            "limits": ["model inputs only", "no physical timing, sensor accuracy, GPIO wiring or current",
                       "HSE, PLL lock and flash latency become ready immediately; no oscillator start-up time"],
        }

    @server.tool()
    def run_experiment(firmware: Firmware = "good", scenario: Scenario | None = None,
                       steps: list[dict] | None = None, part: Part | None = None,
                       clock: Clock = 8, mcu: Mcu = "stm32f103") -> dict[str, Any]:
        """Run one firmware. Default to the device suite. Optional steps replace the preset.
        Inspect describe_lab for supported faults. Select project or external for startup inputs.
        clock=72 rebuilds bundled examples for the 72 MHz profile; supplied images keep their build.
        mcu="stm32f407" runs the opt-in 16 MHz HSI board profile for SHT45, AHT20 or BME280."""
        target, addr = selected(part)
        require_input(firmware, target)
        mcu_prof = None if mcu == "stm32f103" else mcu_profile_by_key(mcu)
        scenario = scenario or target.key
        cases = (target.steps(ROOT / "scenarios" / (scenario + ".json")) if steps is None
                 else parse_steps(steps))
        folder = create_run(EXPERIMENTS, firmware)
        images = {"external": elf} if firmware == "external" else None
        index = run_batch(folder, cases, [firmware], images=images, sensor=target, address=addr,
                          project=project if firmware == "project" else None,
                          signals=signals if firmware == "external" else None, clock_mhz=clock,
                          mcu_profile=mcu_prof)
        report = render(folder, index)
        evidence = load_json(evidence_path(folder, index, firmware))
        key = next((row for row in evidence["rows"] if row["verdict"] != "PASS"), None)
        return {
            "run": folder.name, "report": str(report), "firmware": firmware, "sensor": target.key,
            "mcu_profile": index.get("mcu_profile", "stm32f103"),
            "clock_mhz": index.get("clock_mhz", 8), "sha256": index["images"][firmware],
            "verdict": evidence["verdict"],
            "counts": evidence["counts"], "codes": evidence["codes"],
            "hints": evidence["hints"], "first_issue": key,
        }

    @server.tool()
    def read_evidence(run: str, step: int, variant: str | None = None) -> dict[str, Any]:
        """Recheck the raw session and return the evidence for a 1-based sample number."""
        directory = experiment_folder(run)
        index = check_run(directory)
        if not 1 <= step <= index["steps"]:
            raise ValueError("Sample number outside this experiment")
        key = variant or index["entries"][0]["variant"]
        if key not in index["images"]:
            raise ValueError("Choose one of " + ", ".join(index["images"]))
        record = load_json(evidence_path(directory, index, key))
        return {"run": run, "variant": key, "sample": record["rows"][step - 1],
                "hints": record["hints"], "sha256": index["images"][key],
                "startup": record.get("startup"), "signals": record.get("signals")}

    @server.tool()
    def diagnose_run(run: str, variant: str | None = None) -> dict[str, Any]:
        """Check candidate fault mechanisms against measurements. Return matching samples
        and candidate source lines from that build. These hypotheses require a retest."""
        return diagnose(experiment_folder(run), variant)

    @server.tool()
    def compare_sensors(occupied: list[str], vdd: float | None = None, period_ms: float | None = None,
                        parts: list[Part] | None = None, simulate: bool = False,
                        steps: list[dict] | None = None, use_project: bool = False) -> dict[str, Any]:
        """Screen replacement options. With simulate=true run identical cases on isolated boards.
        Pass use_project=true to substitute the supplied project for its matching candidate."""
        sensors = select_sensors(parts)
        addresses = {sensor.key: sensor.address(address)} if sensor in sensors else {}
        config = conditions(sensors, occupied, vdd, period_ms, addresses)
        if not simulate:
            if steps is not None or use_project:
                raise ValueError("Set simulate=true for custom stimuli or a compiled project")
            return {"preflight": compare_bus(sensors, **config), "simulated": False}
        if use_project and (project is None or project.sensor not in sensors):
            raise ValueError("Include the provided project sensor in parts")
        cases = read_steps(SWAP_SCENARIO) if steps is None else parse_steps(steps)
        folder = create_run(EXPERIMENTS, "swap")
        overrides = {project.sensor.key: project} if use_project else None
        index = run_swap(folder, cases, sensors, config, projects=overrides)
        report = render(folder, index)
        return {"run": folder.name, "report": str(report), "simulated": True,
                "preflight": index["preflight"], "outcomes": index["outcomes"],
                "entries": index["entries"], "exit": index["exit"]}

    @server.tool()
    def try_fix(run: str, variant: str | None = None) -> dict[str, Any]:
        """Try one supported conversion fix in a fresh copy. Recompile, then compare both
        images using the original inputs and eight disjoint additional samples."""
        folder = create_run(EXPERIMENTS, "repair")
        index, result = try_repair(folder, experiment_folder(run), variant)
        report = render(folder, index)
        render(folder / "holdout", check_run(folder / "holdout"))
        return {"run": folder.name, "report": str(report), "diff": str(folder / "change.diff"),
                "hypothesis": index["retest_of"]["hypothesis"], **result}

    @server.tool()
    def retest_driver(run: str, firmware: Firmware, baseline: str | None = None) -> dict[str, Any]:
        """Rebuild the selected replacement and rerun the previous and current ELF on identical
        inputs. Use project after editing local driver sources. No editing is done by this tool."""
        prior = experiment_folder(run)
        index = check_run(prior)
        require_input(firmware, device(index.get("sensor", "sht45")))
        folder = create_run(EXPERIMENTS, "retest")
        result = retest(folder, prior, baseline=baseline, project=project if firmware == "project" else None,
                        elf=elf if firmware == "external" else None,
                        variant=firmware if firmware not in ("external", "project") else None)
        report = render(folder, result)
        return {"run": folder.name, "report": str(report), "exit": result["exit"],
                "entries": result["entries"], "changes": comparison_counts(folder, result),
                "images": result["images"]}

    server.run(transport="stdio")
