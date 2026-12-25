# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads the source of an add-on, without running it, and fails on anything that could harm who installs it.

Usage: python3 check_safety.py ADDON_FOLDER [ZIP]. Needs only Python 3.11 or later; serves any Blender add-on.
"""
import ast
import pathlib
import re
import sys
import tomllib
import zipfile

IMPORTS = {"__future__", "bpy", "bmesh", "gpu", "gpu_extras", "mathutils", "math", "bonsai", "ifcopenshell", "collections", "functools", "itertools"}
CALLS = {"eval", "exec", "compile", "open", "__import__", "input", "breakpoint", "globals", "locals", "vars", "setattr", "delattr"}
# operators and API that touch files, the network, preferences, other add-ons, or run text as code
FORBIDDEN = [
    r"^bpy\.ops\.(wm\.(save|open|read|append|link|url|path|quit|batch|alembic|usd|obj|ply|stl|console)|script|text|preferences|extensions|file|image\.save|render|export|import)",
    r"^bpy\.(utils\.execfile|app\.driver_namespace|app\.handlers|data\.(libraries|texts))",
    r"^bpy\.ops\.object\.delete", r"^bpy\.data\.\w+\.remove$",
    r"\.(as_module|use_scripts_auto_execute|driver_add)$",
]
# the add-on promises not to write to the IFC
IFC_WRITES = [r"ifcopenshell\.(api|open|file)\b", r"\.(create_entity|createIfc\w*|save_project|write)$", r"^bpy\.ops\.bim\.", r"Ifc\.(run|set|link|unlink|execute\w*)$"]
IFC_FIELDS = {"Name", "LongName", "Description", "GlobalId", "Elevation", "ObjectPlacement", "Representation"}
SECRETS = {
    "e-mail": r"[\w.+-]+@(?!users\.noreply\.)[\w-]+\.[a-z]{2,}",
    "key or token": r"(ghp_|github_pat_|sk-|AKIA)\w{10,}|BEGIN [A-Z ]*PRIVATE KEY",
    "path of someone's computer": r"[A-Z]:\\\\?Users\\|/home/\w+/|/Users/\w+/",
    "web address": r"https?://",
}

failures = []


def check(problems, text):
    print("PASS" if not problems else "FAIL", text, *(f"\n     {p}" for p in problems), flush=True)
    failures.extend(problems)


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    parts.append(node.id if isinstance(node, ast.Name) else "?")
    return ".".join(reversed(parts))


def main():
    folder = pathlib.Path(sys.argv[1]).resolve()
    files = sorted(p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    strange = [str(p.relative_to(folder)) for p in files if p.suffix not in (".py", ".toml", ".md", ".txt") and p.name != "LICENSE"]
    check(strange, "only source files, nothing compiled or executable")
    imports, calls, forbidden, writes, bare = [], [], [], [], []
    for path in (p for p in files if p.suffix == ".py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            where = f"{path.name}:{getattr(node, 'lineno', '?')}"
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if not node.level else []
                imports += [f"{where} {n}" for n in names if n.split(".")[0] not in IMPORTS]
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in CALLS:
                    calls.append(f"{where} {node.func.id}()")
                if isinstance(node.func, ast.Name) and node.func.id == "getattr" and not isinstance(node.args[1], ast.Constant):
                    calls.append(f"{where} getattr() with a name decided at run time")
            if isinstance(node, ast.Attribute):
                name = dotted(node)
                forbidden += [f"{where} {name}" for pattern in FORBIDDEN if re.search(pattern, name)]
                if node.attr.startswith("__") and node.attr not in ("__init__", "__name__"):
                    forbidden.append(f"{where} {name}")
                writes += [f"{where} {name}" for pattern in IFC_WRITES if re.search(pattern, name)]
                if isinstance(node.ctx, (ast.Store, ast.Del)) and node.attr in IFC_FIELDS:
                    writes.append(f"{where} changes {name}")
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                bare.append(where)
    check(imports, "imports only Blender, Bonsai and plain computing modules (no network, files or processes)")
    check(calls, "never runs text as code and never opens files")
    check(forbidden, "no Blender operator that saves, opens, deletes, exports or changes preferences")
    check(writes, "never writes to the IFC")
    check(bare, "no error swallowed without a type")
    manifest = tomllib.loads((folder / "blender_manifest.toml").read_text(encoding="utf-8"))
    asked = [f"{k}: {manifest[k]}" for k in ("permissions", "wheels") if manifest.get(k)]
    check(asked, "asks Blender for no permission and brings no third-party package")
    leaks = []
    for path in (p for p in files if p.suffix in (".py", ".toml")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            leaks += [f"{path.name}:{number} {kind}" for kind, pattern in SECRETS.items() if re.search(pattern, line)]
    check(leaks, "no e-mail, key, personal path or web address in the code")
    if len(sys.argv) > 2:
        with zipfile.ZipFile(sys.argv[2]) as z:
            inside = {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}
        outside = {p.relative_to(folder).as_posix(): p.read_bytes() for p in files}
        different = [n for n in sorted(inside.keys() | outside.keys()) if inside.get(n) != outside.get(n)]
        check(different, "the zip holds exactly these files, byte for byte")
        unsafe = [n for n in inside if n.startswith(("/", "\\")) or ".." in n.split("/") or ":" in n]
        check(unsafe, "no file of the zip can land outside the add-on's folder")
    print("RESULT", "FAILED" if failures else "OK")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
