"""Online MCP stdio smoke test (run with the Python environment that has mcp>=2.3,<3 installed).

Usage (from project root):
    python tools/mcp_smoke.py

Spawns `lab.py mcp` using the same Python interpreter, performs a real MCP handshake,
lists tools, calls describe_lab, runs one F103 good build and two F4 (stm32f407) good builds,
then calls read_evidence and independently verifies all saved batches with check_run.
It also exercises the AI repair loop end to end: a swapped-temperature run, diagnose_run,
try_fix (repair plus disjoint holdout inputs) and retest_driver with a rebuilt replacement.
"""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from openmcu.experiment import check_run

EXPECTED_TOOLS = {"preflight", "describe_lab", "run_experiment", "read_evidence",
                  "diagnose_run", "compare_sensors", "try_fix", "retest_driver"}


def parse_payload(result):
    if getattr(result, "isError", False) or getattr(result, "is_error", False):
        raise RuntimeError(f"Tool returned an error result: {result}")
    if getattr(result, "structuredContent", None):
        return result.structuredContent
    texts = [item.text for item in result.content if getattr(item, "text", None)]
    if not texts:
        raise RuntimeError(f"Tool returned no text content: {result}")
    return json.loads(texts[0])


async def run():
    params = StdioServerParameters(command=sys.executable, args=["lab.py", "mcp"], cwd=str(ROOT))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            listed = await session.list_tools()
            names = {tool.name for tool in listed.tools}
            missing = EXPECTED_TOOLS - names
            if missing:
                raise AssertionError(f"MCP server missing expected tools: {sorted(missing)}")
            desc = parse_payload(await session.call_tool("describe_lab", {"part": "sht45"}))
            checks = []
            for part, mcu, verdict in (("sht45", "stm32f103", "PASS"), ("sht45", "stm32f407", "PASS"),
                                       ("bme280", "stm32f407", "PASS")):
                out = parse_payload(await session.call_tool(
                    "run_experiment", {"part": part, "firmware": "good", "mcu": mcu}))
                if out.get("verdict") != verdict:
                    raise AssertionError(f"MCP {part}/{mcu} verdict {out.get('verdict')} != {verdict}: {out}")
                folder = ROOT / "runs" / "agent" / out["run"]
                index = check_run(folder)
                read = parse_payload(await session.call_tool("read_evidence",
                                                               {"run": out["run"], "step": 1}))
                if read.get("variant") != "good" or index.get("mcu_profile", "stm32f103") != mcu:
                    raise AssertionError(f"Evidence mismatch for {out['run']}: {read.keys()}")
                checks.append({"part": part, "mcu": mcu, "verdict": out["verdict"],
                               "counts": out["counts"], "check_ok": True, "read_evidence_ok": True})
            # Repair loop: fail -> diagnose -> fix with holdout inputs -> retest with new build.
            bad = parse_payload(await session.call_tool(
                "run_experiment", {"part": "sht45", "firmware": "swapped"}))
            if bad.get("verdict") != "FAIL":
                raise AssertionError(f"MCP swapped run should fail: {bad}")
            diagnosis = parse_payload(await session.call_tool("diagnose_run", {"run": bad["run"]}))
            if not diagnosis.get("issues", {}).get("BYTE_ORDER"):
                raise AssertionError(f"MCP diagnose_run missed BYTE_ORDER: {diagnosis}")
            fixed = parse_payload(await session.call_tool(
                "try_fix", {"run": bad["run"], "variant": "swapped"}))
            holdout = fixed.get("holdout_changes", {})
            if (fixed.get("verdict") != "PASS" or fixed.get("exit") != 0
                    or fixed.get("hypothesis") != "byte_order"
                    or not holdout.get("fixed") or holdout.get("still_failing")):
                raise AssertionError(f"MCP try_fix did not verify the repair: {fixed}")
            check_run(ROOT / "runs" / "agent" / fixed["run"])
            retested = parse_payload(await session.call_tool(
                "retest_driver", {"run": bad["run"], "firmware": "good"}))
            if retested.get("exit") != 0 or not retested.get("changes", {}).get("fixed"):
                raise AssertionError(f"MCP retest_driver did not confirm the replacement: {retested}")
            check_run(ROOT / "runs" / "agent" / retested["run"])
            repair = {"failed_run": bad["run"], "diagnosis_issues": diagnosis["issues"],
                      "fixed_run": fixed["run"], "hypothesis": fixed["hypothesis"],
                      "holdout_fixed": len(holdout.get("fixed", [])),
                      "retest_run": retested["run"], "retest_exit": retested["exit"],
                      "check_ok": True}
            return {
                "mcp_server": {"name": init.server_info.name, "version": init.server_info.version},
                "tools": sorted(names),
                "describe_lab_part": desc["plan"]["sensor"],
                "runs": checks,
                "repair_loop": repair,
            }


if __name__ == "__main__":
    summary = asyncio.run(run())
    print(json.dumps(summary, ensure_ascii=False, indent=2))
