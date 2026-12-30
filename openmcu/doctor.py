"""Actionable environment self-check for first-time setup (python lab.py doctor)."""

import importlib.util
import sys

from .build import ROOT, find_cube, find_gcc, find_renode, version

RENODE_ZIP_URL = "https://github.com/renode/renode/releases/tag/v1.17.1"
RENODE_SHA256 = "226e7f984e9532847733ef3befe11063a225991e6ad7e7c1423d1f59edf2e744"
GCC_URL = "https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads"


def _tool_probe(finder):
    try:
        path = finder()
        return {"ok": True, "path": str(path), "version": version(path)}
    except Exception as error:
        return {"ok": False, "path": None, "version": None, "error": str(error)}


def collect():
    try:
        drivers = find_cube()
        cube = {"ok": True, "path": str(drivers.parent), "error": None}
    except OSError as error:
        cube = {"ok": False, "path": None, "error": str(error)}
    py_ok = sys.version_info >= (3, 10)
    report = {
        "python": {"ok": py_ok, "version": sys.version.split()[0], "path": sys.executable},
        "renode": _tool_probe(find_renode),
        "arm_gcc": _tool_probe(find_gcc),
        "cube_f1": cube,
        "mcp": {"installed": importlib.util.find_spec("mcp") is not None},
        "pyserial": {"installed": importlib.util.find_spec("serial") is not None},
    }
    report["ready"] = report["renode"]["ok"] and report["arm_gcc"]["ok"]
    report["exit"] = 0 if report["ready"] else 2
    return report


def format_text(report):
    lines = [f"Python {report['python']['version']} · {report['python']['path']}"]
    names = (("renode", "Renode（仿真必需）"), ("arm_gcc", "ARM GCC（编译固件必需）"),
             ("cube_f1", "STM32CubeF1（--cube 可选）"))
    for key, label in names:
        item = report[key]
        if item["ok"]:
            suffix = f" · {item['version']}" if item.get("version") else ""
            lines.append(f"[已就绪] {label}: {item['path']}{suffix}")
        else:
            lines.append(f"[缺失] {label}: {item['error']}")
    for key, label, req in (("mcp", "MCP SDK", "requirements-mcp.txt"),
                            ("pyserial", "串口采集 pyserial", "requirements-uart.txt")):
        state = "已安装" if report[key]["installed"] else f"未安装（按需执行 pip install -r {req}）"
        lines.append(f"[可选] {label}: {state}")

    lines.append("")
    if not report["renode"]["ok"]:
        local_target = ROOT / ".local" / "renode_1.17.1-portable" / "renode.exe"
        lines.extend([
            "安装 Renode 1.17.1（离线可复跑的关键依赖）：",
            f"  1. 下载 Windows 便携 ZIP：{RENODE_ZIP_URL}",
            f"     官方 ZIP SHA-256：{RENODE_SHA256}",
            f"  2. 解压到 {local_target}（或加入 PATH，或设置环境变量 RENODE 指向 renode.exe）。",
        ])
    if not report["arm_gcc"]["ok"]:
        lines.extend([
            "安装 ARM GNU 工具链：",
            f"  1. 下载页：{GCC_URL}（或使用 PlatformIO 自动安装的 toolchain-gccarmnoneeabi）。",
            "  2. 将 arm-none-eabi-gcc 所在 bin 目录加入 PATH，或设置环境变量 ARM_GCC 指向可执行文件。",
        ])
    if not report["cube_f1"]["ok"]:
        lines.append("提示：--cube / qualify --cube 需要 STM32CubeF1（含 Drivers 目录），可设置 STM32CUBE_F1 指向其根目录。")
    if report["ready"]:
        lines.extend([
            "必需工具已就绪，建议按以下顺序完成首次验证：",
            "  python lab.py check demo/comparison     # 仅用标准库核对随包证据（秒级）",
            "  python lab.py qualify --jobs 4          # 实跑一轮对照矩阵，确认仿真链路可用",
            "  python lab.py studio --open             # 打开本地网页实验台",
        ])
    else:
        lines.append("配置好环境变量后重新运行 python lab.py doctor 复查（新开的终端才会继承新环境变量）。")
    return "\n".join(lines)
