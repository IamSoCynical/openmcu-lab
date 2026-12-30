"""Short-lived, user-selected input files for the local Studio."""

import base64
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from .build import check_elf, sha
from .devices import SHT45, device
from .experiment import check_run, run_batch
from .project import inspect_project, read_project, test_plan
from .retest import retest
from .scenarios import read_steps
from .signals import resolve_signals
from .swap import run_swap, select_sensors

MAX_BODY = 9 * 1024 * 1024
MAX_FILES = 512
MAX_CONTENT = 6 * 1024 * 1024
PROJECT_SUFFIXES = {".c", ".h", ".inc", ".ioc", ".uvproj", ".uvprojx"}
PROJECT_NAMES = {"openmcu.json", "platformio.ini", "license"}
RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"{prefix}{n}" for prefix in ("COM", "LPT") for n in range(1, 10)}
    | {"COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"}
)
BUILTINS = {
    "sensirion": SHT45.example / "sensirion",
    "libdriver": device("aht20").example / "libdriver",
    "bosch": device("bme280").example / "bosch",
}


def is_reserved_name(part):
    """Cross-platform Windows reserved-name check (Path.is_reserved is deprecated)."""
    return part.partition(".")[0].upper() in RESERVED_NAMES


def input_path(raw):
    """Accept browser relative names, including spaces and non-ASCII letters."""
    if not isinstance(raw, str) or not raw or len(raw) > 400:
        raise ValueError("文件名为空或超过长度限制。")
    for part in raw.split("/"):
        if (not part or part.startswith(".") or part.endswith((" ", "."))
                or not part.isprintable() or re.search(r'[\\:*?"<>|]', part)
                or is_reserved_name(part)):
            raise ValueError("请使用目录内的相对文件名。")
    return Path(PurePosixPath(raw))


def copy_inputs(root, files, kind):
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        raise ValueError(f"请选择 1 至 {MAX_FILES} 个工程输入文件。")
    if kind != "project" and len(files) != 1:
        raise ValueError("每次请选择一个固件或解码器。")
    total = 0
    names = set()
    for item in files:
        if not isinstance(item, dict) or set(item) != {"name", "data"}:
            raise ValueError("文件数据格式错误。")
        name = input_path(item["name"])
        suffix = name.suffix.lower()
        if kind == "project":
            allowed = suffix in PROJECT_SUFFIXES or name.name.lower() in PROJECT_NAMES
        elif kind == "elf":
            allowed = suffix in (".elf", ".axf")
        else:
            allowed = kind == "driver" and suffix == ".c"
        if not allowed or name.as_posix().casefold() in names:
            raise ValueError(f"不支持或重复的文件 {name.name}")
        names.add(name.as_posix().casefold())
        if not isinstance(item["data"], str):
            raise ValueError("请重新选择源文件。")
        contents = base64.b64decode(item["data"], validate=True)
        total += len(contents)
        if total > MAX_CONTENT:
            raise ValueError("所选文件超过 6 MiB，请缩小到驱动目录。")
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(contents)
    return root if kind == "project" else target


@contextmanager
def selected_input(spec, connected=None):
    """The browser can name a supplied driver, never an arbitrary host path."""
    if not isinstance(spec, dict) or set(spec) - {"kind", "files", "sensor", "address", "signals"}:
        raise ValueError("请输入驱动或固件信息。")
    kind = spec.get("kind")
    if not isinstance(kind, str):
        raise ValueError("请选择输入类型。")
    if "signals" in spec and kind != "elf":
        raise ValueError("仅支持从含变量符号的 ELF 读取内存。")
    with tempfile.TemporaryDirectory(prefix="openmcu-") as tmp:
        project = driver = elf = None
        if kind in BUILTINS or kind == "connected":
            source = BUILTINS.get(kind, connected)
            if source is None or spec.get("files"):
                raise ValueError("请在启动时指定 --project。")
        else:
            source = copy_inputs(Path(tmp), spec.get("files"), kind)
        if kind == "elf":
            check_elf(source)
            elf = source
            sensor = device(spec.get("sensor"))
        elif kind == "driver":
            driver = source
            sensor = SHT45
        else:
            project = read_project(source)
            sensor = project.sensor
        address = sensor.address(spec.get("address"))
        plan = test_plan(sensor, address, project)
        plan["kind"] = kind
        if elf or driver:
            plan["file"] = source.name
            plan["sha256"] = sha(source)
            if "signals" in spec:
                plan["fields"] = resolve_signals(elf, spec["signals"])
                plan["signals"] = spec["signals"]
        elif kind in ("project", "connected"):
            discovery = inspect_project(source).get("discovery")
            if discovery:
                plan["configurations"] = discovery["configurations"]
        yield plan, sensor, address, project, driver, elf


def run_input(folder, body, published, connected, progress):
    if not isinstance(body, dict) or set(body) != {"input", "source", "variant", "mode", "plan"}:
        raise ValueError("请先检查一次输入文件。")
    route = body["source"]
    mode = body["mode"]
    if not isinstance(route, str) or route not in published or mode not in ("suite", "retest", "swap"):
        raise ValueError("实验来源或运行方式无效。")
    with selected_input(body["input"], connected) as (plan, sensor, address, project, driver, elf):
        if plan != body["plan"]:
            raise ValueError("检查后文件或参数已修改，请重新检查再运行。")
        if mode == "suite":
            progress.reset(1)
            key = "driver" if driver else "external" if elf else "project"
            return run_batch(folder, sensor.steps(), [key], sensor=sensor, address=address,
                             project=project, driver=driver, images={key: elf} if elf else None,
                             notify=progress.update, signals=plan.get("signals"))
        baseline = published[route]
        index = check_run(baseline)
        if mode == "swap":
            if index["mode"] != "swap" or sensor.key not in index["candidates"] or driver:
                raise ValueError("在换型报告中选择匹配的完整驱动或 ELF。")
            config = index["conditions"]
            if address != config["addresses"][sensor.key]:
                raise ValueError("驱动地址和当前换型实验不一致。")
            candidates = select_sensors(index["candidates"])
            progress.reset(len(candidates))
            return run_swap(folder, read_steps(baseline / "scenario.json"), candidates, config,
                            projects={sensor.key: project} if project else None,
                            images={sensor.key: elf} if elf else None,
                            signals={sensor.key: plan["signals"]} if plan.get("signals") else None,
                            replay=baseline, notify=progress.update)
        variant = body["variant"]
        if index["mode"] == "swap":
            if sensor.key not in index["candidates"]:
                raise ValueError("候选器件与当前实验不同。")
            baseline = baseline / sensor.key
            index = check_run(baseline)
            variant = None
        if device(index.get("sensor", "sht45")) != sensor or sensor.address(index.get("address")) != address:
            raise ValueError("复测需要相同的器件和地址。")
        if plan.get("signals") != index.get("signals"):
            raise ValueError("对照实验需要相同的观测配置。")
        progress.reset(2)
        return retest(folder, baseline, baseline=variant, project=project, elf=elf, driver=driver,
                      notify=progress.update)
