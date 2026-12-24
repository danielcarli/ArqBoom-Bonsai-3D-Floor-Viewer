# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs every test of the add-on and prints one line for each.

Usage: python3 tests/run_tests.py --blender BLENDER [--zip ADDON.zip] [--jobs 3] [--only NAME ...] [--ifc PROJECT.ifc]
Blender needs Bonsai and the add-on installed, and a screen (on a server: xvfb-run).
"""
import argparse
import concurrent.futures
import os
import pathlib
import re
import signal
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
ERRORS = re.compile(r"^(FAIL .*|Traceback.*|\w+Error: .*|.*Segmentation fault.*|ArqBoom Floor Viewer: .*)", re.M)


def run(command, limit):
    start = time.time()
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
        text = process.communicate(timeout=limit)[0]
        code = process.returncode
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)    # Blender and whatever started it (xvfb-run)
        code, text = "hung", process.communicate()[0]
    problems = list(dict.fromkeys(ERRORS.findall(text)))
    if code == "hung":
        problems.append(f"no answer after {limit} s")
    elif "RESULT OK" not in text and not problems:
        problems.append(f"Blender closed by itself (code {code})")
    return problems, text, time.time() - start


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--blender", required=True)
    p.add_argument("--zip")
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--only", nargs="*")
    p.add_argument("--ifc", help="a real project, for one more run of check_views.py")
    a = p.parse_args()
    temp = pathlib.Path(tempfile.mkdtemp(prefix="arqboom-"))
    make = "import sys,runpy\nfor a in (['one.ifc','IFC4','3','mm'],['two.ifc','IFC2X3','4','m'],['large.ifc','IFC4','10','mm','rooms','500']):\n sys.argv=['x',%r+'/'+a[0],*a[1:]]\n runpy.run_path(%r)" % (str(temp), str(HERE / "make_sample.py"))
    subprocess.run([a.blender, "-b", "--python-expr", make], capture_output=True, check=True)
    one, two = str(temp / "one.ifc"), str(temp / "two.ifc")
    names = re.findall(r"@define\ndef (\w+)", (HERE / "check_robust.py").read_text())
    tests = {"safety": ([sys.executable, str(HERE / "check_safety.py"), str(HERE.parent / "arqboom_floor_viewer"), *([a.zip] if a.zip else [])], 30)}
    for label, path in (("views_ifc4", one), ("views_ifc2x3", two), *([("views_real", a.ifc)] if a.ifc else [])):
        tests[label] = ([a.blender, "--python", str(HERE / "check_views.py"), "--", path], 240)
    for name in names:
        (temp / name).mkdir()
        copy = temp / name / "project.ifc"
        copy.write_bytes((temp / "one.ifc").read_bytes())
        tests[name] = ([a.blender, "--python", str(HERE / "check_robust.py"), "--", name, str(copy), two, str(temp)], 150)
    if a.only:
        tests = {n: t for n, t in tests.items() if n in a.only}
    # measured alone, at the end, so that the other tests do not slow them down
    slow = {"speed_large": str(temp / "large.ifc"), **({"speed_real": a.ifc} if a.ifc else {})}
    slow = {n: ([a.blender, "--python", str(HERE / "check_speed.py"), "--", path], 280) for n, path in slow.items() if not a.only or n in a.only}
    failed = 0

    def report(name, problems, text, seconds):
        (temp / f"{name}.log").write_text(text)
        lines = [f"\n     {x[:220]}" for x in problems[:8]]
        if name.startswith("speed"):
            lines += [f"\n     {x}" for x in re.findall("^(?:INFO|PASS) (.*)", text, re.M)]
        print("FAIL" if problems else "PASS", name, f"({len(re.findall('^PASS', text, re.M))} checks, {seconds:.0f} s)", *lines, flush=True)
        return bool(problems)

    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        waiting = {pool.submit(run, *t): n for n, t in tests.items()}
        for job in concurrent.futures.as_completed(waiting):
            failed += report(waiting[job], *job.result())
    for name, test in slow.items():
        failed += report(name, *run(*test))
    tests |= slow
    print(f"{len(tests) - failed} of {len(tests)} tests passed. Logs: {temp}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
