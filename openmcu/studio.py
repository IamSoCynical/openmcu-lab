"""Local-only experiment viewer, scenario editor and selected driver importer."""

import json
import re
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .bench import check_bus
from .build import MUTATIONS, find_gcc, firmware_choices
from .devices import device
from .experiment import check_run, create_run, load_json, project_tree, run_batch
from .imports import MAX_BODY, run_input, selected_input
from .profiles import profile as mcu_profile_by_key, variants_for
from .project import project_from_snapshot, read_project
from .repair import try_repair
from .report import page, render
from .scenarios import ROOT, parse_steps
from .swap import conditions, run_swap, select_sensors


class Progress:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset(0)

    def reset(self, count):
        with self.lock:
            self.total = count
            self.finished = 0
            self.running = set()

    def update(self, event):
        key = event.get("sensor") or event.get("variant")
        with self.lock:
            if event["event"] == "running":
                self.running.add(key)
            elif event["event"] == "finish":
                self.running.discard(key)
                self.finished += 1

    def snapshot(self):
        with self.lock:
            return {"total": self.total, "finished": self.finished, "running": sorted(self.running)}


def parse_request(body, published):
    if not isinstance(body, dict) or set(body) - {"source", "variants", "steps", "conditions", "clock", "mcu"}:
        raise ValueError("需要场景和固件列表。")
    source = body.get("source", "/")
    if not isinstance(source, str) or source not in published:
        raise ValueError("请选择已加载的实验。")
    folder = published[source]
    reference = check_run(folder)
    base_mcu = reference.get("mcu_profile") or "stm32f103"
    mcu = body.get("mcu", base_mcu)
    if not isinstance(mcu, str) or mcu not in ("stm32f103", "stm32f407"):
        raise ValueError("板卡 MCU 只支持 stm32f103 或 stm32f407。")
    base_clock = reference.get("clock_mhz", 8)
    clock = body.get("clock", base_clock)
    if type(clock) is not int or clock not in (8, 72):
        raise ValueError("时钟只支持 8 MHz 或 72 MHz。")
    if mcu == "stm32f407":
        if "clock" in body and clock != 8:
            raise ValueError("stm32f407 profile 固定 16 MHz HSI，不支持 72 MHz 时钟；请先切回 stm32f103。")
        clock = 8
    steps = parse_steps(body.get("steps"))
    variants = body.get("variants")
    if (not isinstance(variants, list) or not variants
            or any(not isinstance(key, str) or key not in reference["images"] for key in variants)
            or len(set(variants)) != len(variants)):
        raise ValueError("请选择已加载的固件。")
    if reference["mode"] == "swap":
        if mcu != base_mcu:
            raise ValueError("换型实验暂不支持在网页切换 MCU 板卡，请打开单器件实验。")
        if clock != base_clock:
            raise ValueError("换型实验暂不支持在网页切换时钟，请打开单器件实验。")
        sensors = select_sensors(variants)
        settings = body.get("conditions", reference["conditions"])
        if not isinstance(settings, dict) or set(settings) != set(reference["conditions"]):
            raise ValueError("请核对供电、地址与周期。")
        config = conditions(sensors, **settings)
        for sensor in sensors:
            sensor.validate(steps)
        changed = config["addresses"] != reference["conditions"]["addresses"]
        if changed and reference["children"].get("bme280", {}).get("variant") != "good":
            raise ValueError("外部工程变更地址需通过命令行重新构建。")
        return folder, steps, variants, config, changed, clock, mcu
    if len(variants) > 2 or "conditions" in body:
        raise ValueError("单器件实验支持一次复测一到两个固件。")
    sensor = device(reference.get("sensor", "sht45"))
    sensor.validate(steps)
    if mcu != base_mcu:
        check_mcu_rebuild(reference, mcu, variants, sensor)
    elif mcu == "stm32f103" and clock != base_clock and not can_rebuild_clock(reference, sensor, variants):
        raise ValueError("当前固件不支持在实验台切换时钟重新构建（支持内置版本及带已核对源码快照的驱动/工程；"
                         "无源码的外部预编译 ELF 或 SRAM 周期实验请改用命令行 --clock）。")
    return folder, steps, variants, None, False, clock, mcu


def check_mcu_rebuild(reference, target_mcu, variants, sensor):
    """Validate source-only variant rebuilds when switching MCU profiles on the web."""
    if reference.get("signals") or reference.get("retest_of"):
        raise ValueError("SRAM 周期实验或复测基线不支持在网页跨 MCU 切换，请改用命令行构建。")
    if target_mcu == "stm32f407":
        if sensor.key not in mcu_profile_by_key(target_mcu)["sensor_keys"]:
            raise ValueError(f"目标板 stm32f407 不支持传感器 {sensor.key}。")
        allowed = variants_for(mcu_profile_by_key(target_mcu), sensor.key)
    else:
        allowed = firmware_choices(sensor)
    bad = [key for key in variants if key not in allowed]
    if bad:
        raise ValueError(f"变体 {', '.join(bad)} 不支持在网页按 {target_mcu} 从内置源码重新构建；"
                         f"可选内置变体：{', '.join(allowed)}。")


def can_rebuild_clock(reference, sensor, variants):
    """Cross-clock rebuild is allowed for built-ins and verified project/driver snapshots."""
    if reference.get("signals") or reference.get("retest_of"):
        return False
    projects = reference.get("projects", {})
    for variant in variants:
        if variant in firmware_choices(sensor):
            continue
        manifest = projects.get(variant, {})
        if variant == "project" and manifest and manifest.get("interface") != "sht45-decoder":
            continue
        if variant == "driver" and manifest.get("interface") == "sht45-decoder":
            continue
        return False
    return True


def run_cross_clock(dest, src, steps, variants, clock, notify=None):
    """Rebuild snapshot-backed driver/project variants or built-ins at another clock."""
    previous = load_json(Path(src) / "result.json")
    common = dict(jobs=2, clock_mhz=clock, notify=notify)
    if "project" in variants and "project" not in firmware_choices(device(previous.get("sensor", "sht45"))):
        manifest = previous["projects"]["project"]
        project = project_from_snapshot(Path(src) / "project" / project_tree(manifest), manifest)
        return run_batch(dest, steps, ["project"], project=project,
                         address=previous.get("address"), **common)
    if variants == ["driver"] and previous.get("projects", {}).get("driver", {}).get("interface") == "sht45-decoder":
        driver = Path(src) / "driver" / project_tree(previous["projects"]["driver"]) / "sht45.c"
        return run_batch(dest, steps, ["driver"], driver=driver, clock_mhz=clock, jobs=2, notify=notify)
    return run_batch(dest, steps, variants, sensor=device(previous.get("sensor", "sht45")),
                     address=previous.get("address"), **common)


def most_recent():
    candidates = sorted((ROOT / "runs").glob("*/result.json"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    for result in candidates:
        try:
            index = load_json(result)
            if index["mode"] == "qualify" and index["exit"] == 0:
                return result.parent
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def serve(folder=None, port=0, open_browser=False, connected=None):
    home_index = None
    connection = None
    if connected:
        connected = Path(connected).resolve()
        selected = read_project(connected)
        connection = {"name": selected.root.name, "sensor": selected.sensor.key}
    controls = most_recent()
    if folder is None and (ROOT / "demo" / "swap" / "result.json").is_file():
        folder = ROOT / "demo" / "swap"
    if folder is None:
        folder = controls
    if folder is None and (ROOT / "demo" / "comparison" / "result.json").is_file():
        try:
            find_gcc()
        except FileNotFoundError:
            folder = ROOT / "demo" / "comparison"
    if folder is None:
        from .scenarios import read_steps
        folder = create_run(ROOT / "runs", "controls")
        home_index = run_batch(folder, read_steps(), list(MUTATIONS), jobs=4, qualify=True)
    if home_index is None:
        home_index = check_run(folder)
    folder = Path(folder)
    output = ROOT / "runs" / "studio"
    busy = threading.Lock()
    progress = Progress()
    published = {"/": folder}
    navigation = {"/": "传感器换型" if home_index["mode"] == "swap" else "当前实验"}
    for key, title in (("swap", "传感器换型"), ("upstream", "上游驱动"), ("comparison", "SHT45 字节序"),
                       ("aht20", "AHT20 忙态与校验"), ("bme280", "BME280 补偿"),
                       ("hs3001", "HS3001 状态位"), ("retest", "修复复测"), ("periodic", "周期固件"),
                       ("wiring", "引脚与时钟"),                        ("clock72", "72 MHz 时钟"), ("f4-sht45", "F4 SHT45 验证"),
                       ("f4-aht20", "F4 AHT20 验证"), ("f4-bme280", "F4 BME280 验证"),
                       ("f4-hs3001", "F4 HS3001 验证")):
        target = ROOT / "demo" / key
        if (target / "result.json").is_file() and target.resolve() != folder.resolve():
            navigation["/" + key] = title
            published["/" + key] = target
    if controls and controls.resolve() != folder.resolve():
        published["/controls"] = controls
        navigation["/controls"] = "本机对照批次"

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body, status=200, mime="text/html"):
            raw = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(raw)

        def json_reply(self, value, status=200):
            self.reply(json.dumps(value, ensure_ascii=False), status, "application/json")

        def do_GET(self):
            if self.headers.get("Host") != host:
                self.send_error(403)
                return
            if self.path == "/progress":
                self.json_reply(progress.snapshot())
            elif self.path == "/favicon.ico":
                self.reply("", 204)
            elif self.path in published:
                try:
                    dest = published[self.path]
                    self.reply(page(dest, check_run(dest), live=True, navigation=navigation, connected=connection))
                except (OSError, KeyError, TypeError, ValueError):
                    self.send_error(409, "Evidence missing or changed")
            else:
                self.send_error(404)

        def do_POST(self):
            if (self.path not in ("/run", "/preflight", "/inspect", "/project", "/repair") or self.headers.get("Host") != host
                    or self.headers.get("Origin") != origin):
                self.send_error(403)
                return
            if self.headers.get_content_type() != "application/json":
                self.json_reply({"error": "请提交 JSON 场景。"}, 415)
                return
            size = self.headers.get("Content-Length", "")
            maximum = MAX_BODY if self.path in ("/project", "/inspect") else 65536
            if not re.fullmatch(r"[0-9]{1,8}", size) or not 1 <= int(size) <= maximum:
                self.json_reply({"error": "输入体积超过限制，请缩小到驱动目录。"}, 413)
                return
            try:
                body = json.loads(self.rfile.read(int(size)).decode("utf-8"))
                if self.path == "/inspect":
                    with selected_input(body, connected) as (plan, *_):
                        self.json_reply(plan)
                    return
                if self.path == "/preflight":
                    if not isinstance(body, dict):
                        raise ValueError("请输入预检条件。")
                    sensor = device(body.pop("sensor", "sht45"))
                    address = sensor.address(body.pop("address", None))
                    if set(body) != {"occupied", "wait_ms", "vdd", "period_ms"}:
                        raise ValueError("请输入同总线地址、传感器供电、测量等待和采样周期。")
                    addresses = body["occupied"]
                    if not isinstance(addresses, list) or not all(isinstance(s, str) for s in addresses):
                        raise ValueError("设备列表格式错误。")
                    self.json_reply(check_bus(**body, sensor=sensor, address=address))
                    return
                if self.path == "/run":
                    src, steps, variants, config, rebuild, clock, mcu = parse_request(body, published)
                if self.path == "/repair":
                    if (not isinstance(body, dict) or set(body) != {"source","variant","sha256"}
                            or not isinstance(body["source"], str) or body["source"] not in published):
                        raise ValueError("请选择已加载的基线和固件。")
                    src = published[body["source"]]
                    baseline = check_run(src)
                    if (not isinstance(body["variant"], str) or body["variant"] not in baseline["images"]
                            or body["sha256"] != baseline["images"][body["variant"]]):
                        raise ValueError("基线已经变化，请重新加载。")
            except (OSError, KeyError, TypeError, ValueError, RecursionError, OverflowError) as err:
                self.json_reply({"error": str(err)}, 400)
                return
            if not busy.acquire(blocking=False):
                self.json_reply({"error": "另一项本地仿真正在运行，完成后可重试。"}, 409)
                return
            try:
                prefix = {"/project": "project", "/repair": "repair"}.get(self.path, "scenario")
                dest = create_run(output, prefix)
                if self.path == "/repair":
                    progress.reset(4)
                    index, _ = try_repair(dest, src, body["variant"], progress.update)
                    render(dest / "holdout", check_run(dest / "holdout"))
                elif self.path == "/project":
                    progress.reset(0)
                    index = run_input(dest, body, published, connected, progress)
                elif config:
                    progress.reset(len(variants))
                    index = run_swap(dest, steps, select_sensors(variants), config, replay=src,
                                     rebuild_address=rebuild, notify=progress.update)
                else:
                    progress.reset(len(variants))
                    prev = load_json(src / "result.json")
                    base_mcu = prev.get("mcu_profile") or "stm32f103"
                    base_clock = prev.get("clock_mhz", 8)
                    target_sensor = device(prev.get("sensor", "sht45"))
                    if mcu != base_mcu:
                        if mcu == "stm32f407":
                            index = run_batch(dest, steps, variants, jobs=2, sensor=target_sensor,
                                              address=prev.get("address"), clock_mhz=8,
                                              mcu_profile=mcu_profile_by_key(mcu), notify=progress.update)
                        else:
                            index = run_batch(dest, steps, variants, jobs=2, clock_mhz=clock,
                                              sensor=target_sensor, address=prev.get("address"),
                                              notify=progress.update)
                    elif mcu == "stm32f407":
                        index = run_batch(dest, steps, variants, jobs=2, replay=src, clock_mhz=clock,
                                          mcu_profile=mcu_profile_by_key(mcu), notify=progress.update)
                    elif clock != base_clock:
                        index = run_cross_clock(dest, src, steps, variants, clock, progress.update)
                    else:
                        index = run_batch(dest, steps, variants, jobs=2, replay=src, notify=progress.update)
                render(dest, index)
                route = "/" + dest.name
                published[route] = dest
                self.json_reply({"page": route})
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as err:
                self.json_reply({"error": str(err)}, 500)
            finally:
                busy.release()

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.daemon_threads = False
        host = f"127.0.0.1:{server.server_port}"
        origin = "http://" + host
        print(f"{origin}/  ·  Ctrl+C stops the local studio", flush=True)
        if open_browser:
            webbrowser.open(origin + "/")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
