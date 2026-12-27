"""Build one design and run one cocotb test file. Called by axiom.py.

Usage: python simrun.py job.json
Exit codes: 0 all tests passed, 1 a test failed, 2 the design did not compile,
3 the simulator or the test file broke before any test finished.
"""
import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def main() -> int:
    job = json.loads(Path(sys.argv[1]).read_text())
    try:
        from cocotb_tools.runner import get_runner
    except ImportError:
        from cocotb.runner import get_runner  # cocotb 1.8 and 1.9

    build = Path(job["build_dir"])
    results = build / "results.xml"
    results.unlink(missing_ok=True)
    runner = get_runner(job["sim"])
    args = ["-Wno-fatal"] if job["sim"] == "verilator" else []
    try:
        runner.build(
            sources=[Path(s) for s in job["sources"]],
            includes=[Path(p) for p in job["includes"]],
            hdl_toplevel=job["top"], build_dir=build, build_args=args,
            parameters=job["params"], timescale=("1ns", "1ps"), always=True,
        )
    except (Exception, SystemExit) as err:
        print(f"AXIOM build failed: {err}", file=sys.stderr)
        return 2

    for name, source in job["data"]:
        link = build / name
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.exists():
            link.symlink_to(source)
    # cocotb hands this process's import path to the simulator, so add the tests here
    sys.path.insert(0, job["test_dir"])
    path = os.pathsep.join(p for p in sys.path if p)
    # one seed for every run, or tests with random inputs would give a new score each time
    seed = os.environ.get("COCOTB_RANDOM_SEED") or os.environ.get("RANDOM_SEED") or "1"
    try:
        runner.test(
            hdl_toplevel=job["top"], test_module=job["test_module"], build_dir=build,
            test_dir=build, results_xml=str(results), seed=seed, 
            extra_env={"PYTHONPATH": path, "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except (Exception, SystemExit) as err:
        print(f"AXIOM test run ended early: {err}", file=sys.stderr)

    if not results.exists():
        return 3
    cases = [c for c in ET.parse(results).iter("testcase") if c.find("skipped") is None]
    failed = [c.get("name") for c in cases if c.find("failure") is not None or c.find("error") is not None]
    print("AXIOM RESULT " + json.dumps({"tests": len(cases), "failed": failed}))
    if not cases:
        return 3
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
