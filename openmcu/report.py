"""A portable report with no network or asset dependencies."""

import json

from .diagnosis import diagnose
from .experiment import load_json
from .devices import device
from .project import test_plan
from .repair import propose
from .retest import comparison_counts
from .scenarios import ROOT, read_steps


def evidence_path(folder, index, variant, number=1):
    if index["mode"] == "swap":
        folder = folder / variant
        variant = index["children"][variant]["variant"]
    return folder / variant / f"r{number:02d}" / "evidence.json"


def page(folder, index, live=False, navigation=None, connected=None):
    items = []
    runs = []
    interfaces = {}
    signal_maps = {}
    for entry in index["entries"]:
        path = evidence_path(folder, index, entry["variant"], entry["round"])
        record = load_json(path)
        # Repeated identical outcomes share one payload in the self-contained HTML.
        item = {key: record[key] for key in ("rows", "warnings", "hints", "label", "boot")}
        if "startup" in record:
            item["startup"] = record["startup"]
        if "signals" in record:
            item["signals"] = record["signals"]
        if record["verdict"] == "FAIL":
            detail = diagnose(folder, entry["variant"], entry["round"], index, include_source=live)
            item["hypotheses"] = detail["hypotheses"]
            if live:
                item["locations"] = detail["locations"]
                if index["mode"] != "swap" and not index.get("retest_of") and index["rounds"] == 1:
                    item["proposal"] = propose(detail)
        if index["mode"] == "swap":
            key = entry["variant"]
            item["label"] = device(key).part
            child = load_json(folder / key / "result.json")
            variant = index["children"][key]["variant"]
            interfaces[key] = child.get("projects", {}).get(variant, {}).get("interface", variant)
            if child.get("signals"):
                signal_maps[key] = child["signals"]
        if item not in items:
            items.append(item)
        runs.append({**entry, "payload": items.index(item)})
    if index["mode"] == "swap":
        targets = index["conditions"]["addresses"]
        presets = ["swap"]
    else:
        name = index.get("sensor", "sht45")
        targets = {name: index.get("address")}
        presets = [name, "swap"]
        if name == "sht45":
            presets.extend(["timing", "recovery"])
    plans = {key: test_plan(device(key), address, clock_mhz=index.get("clock_mhz", 8))
             for key, address in targets.items()}
    scenarios = {name: [step.record() for step in read_steps(ROOT / "scenarios" / (name + ".json"))]
                 for name in presets}
    result = {}
    if set(index["images"]) == {"before", "after"}:
        result["changes"] = comparison_counts(folder, index)
    if index.get("retest_of", {}).get("additional_check"):
        result["repair"] = load_json(folder / "repair.json")
        additional = load_json(folder / "holdout" / "result.json")
        result["extra"] = {entry["variant"]: load_json(
            evidence_path(folder / "holdout", additional, entry["variant"]))["rows"]
            for entry in additional["entries"]}
    if live and index.get("retest_of", {}).get("diff_sha256"):
        with (folder / "change.diff").open(encoding="utf-8", errors="replace") as stream:
            result["diff"] = stream.read(64000)
    data = json.dumps({**index, **result, "entries": runs, "payloads": items, "live": live,
                       "plans": plans, "presets": scenarios, "navigation": navigation or {},
                       "interfaces": interfaces, "connected": connected, "signalMaps": signal_maps},
                      ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False)
    template = (ROOT / "openmcu" / "report.html").read_text(encoding="utf-8")
    if not live:
        start = template.index('  <dialog id="inputDialog"')
        end = template.index('  <dialog id="selection"')
        template = template[:start] + template[end:]
    content = template.replace("<!--LAB_CSS-->", (ROOT / "openmcu" / "report.css").read_text(encoding="utf-8"))
    content = content.replace("<!--LAB_JS-->", (ROOT / "openmcu" / "report.js").read_text(encoding="utf-8"))
    if live:
        content = content.replace("<!--INPUT_JS-->", (ROOT / "openmcu" / "inputs.js").read_text(encoding="utf-8"))
    return content.replace("<!--LAB_DATA-->", data.replace("<", r"\u003c"))


def render(folder, index):
    content = page(folder, index)
    target = folder / "index.html"
    target.write_text(content, encoding="utf-8")
    return target
