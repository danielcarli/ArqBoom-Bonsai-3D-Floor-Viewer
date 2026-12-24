# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks the views on a model. Needs a window: blender --python tests/check_views.py -- MODEL.ifc [SCREENSHOT_PREFIX]"""
import os
import subprocess
import sys
import traceback

import bpy

KEY = "arqboom_floor_viewer"
args = sys.argv[sys.argv.index("--") + 1:]
path, shots = os.path.abspath(args[0]), args[1] if len(args) > 1 else None
failures = []


def check(ok, text):
    print("PASS" if ok else "FAIL", text, flush=True)
    if not ok:
        failures.append(text)


def window():
    return bpy.context.window_manager.windows[0]


def shot(name):
    if not shots:
        return
    w = window()
    with bpy.context.temp_override(window=w, screen=w.screen):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
    env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
    size = f"{w.width}x{w.height}"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "x11grab", "-video_size", size, "-i", env["DISPLAY"],
                    "-frames:v", "1", f"{shots}{name}.png"], env=env)


def create():
    with bpy.context.temp_override(window=window()):
        bpy.ops.arqboom.create_floor_views("INVOKE_DEFAULT")


def views():
    return [w for w in bpy.data.workspaces if w.get(KEY)]


def script():
    import bonsai.tool as tool
    import ifcopenshell.util.element as util

    bpy.context.preferences.view.show_splash = False
    bpy.ops.bim.load_project(filepath=path)
    yield 1
    ifc = tool.Ifc.get()
    storeys = {s.GlobalId: s for s in ifc.by_type("IfcBuildingStorey")}
    expected = min(len(storeys), 16) + 1
    before = len(ifc.by_type("IfcRoot"))
    create()
    for _ in range(200):
        if len(views()) == expected and window().workspace.get(KEY) == "WHOLE":
            break
        yield 0.3
    yield 1
    print("tabs", [w.name for w in bpy.data.workspaces])
    check(len(views()) == expected, f"{expected} tabs created, {len(views())} found")
    for i, w in enumerate(views()):
        window().workspace = w
        yield 0.6
        area = max((a for a in window().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
        space = area.spaces.active
        shown = [e for o in bpy.data.objects if o.type == "MESH" and (e := tool.Ifc.get_entity(o)) and o.visible_in_viewport_get(space)]
        if w[KEY] != "WHOLE":
            wrong = {e.Name for e in shown if util.get_container(e) != storeys[w[KEY]]}
            covers = {e.Name for e in shown if e.is_a("IfcRoof") or util.get_predefined_type(e) in ("CEILING", "ROOF")}
            check(not wrong and not covers, f"{w.name}: {len(shown)} pieces, other storeys {wrong or 0}, ceiling or roof {covers or 0}")
            check("Tall column" not in {e.Name for e in shown}, f"{w.name}: no piece crossing to the storey above")
            walls = sum(util.get_container(e) == storeys[w[KEY]] for e in ifc.by_type("IfcWall"))
            check(sum(e.is_a("IfcWall") for e in shown) == walls, f"{w.name}: all its {walls} walls")
        if i < 6:
            shot(str(i))
    check(len(ifc.by_type("IfcRoot")) == before, "nothing added to the IFC by the views")
    # a piece created in any tab has to show up in the tab of its storey, and only there
    floors = [w for w in views() if w[KEY] != "WHOLE" and any(util.get_container(e) == storeys[w[KEY]] for e in ifc.by_type("IfcWall"))]
    target = floors[0]
    wall = next(e for e in ifc.by_type("IfcWall") if util.get_container(e) == storeys[target[KEY]])
    whole = next(w for w in views() if w[KEY] == "WHOLE")
    for start in (target, whole, floors[1]):
        window().workspace = whole if start == floors[1] else start      # the wall is not selectable in floors[1]
        yield 0.6
        area = max((a for a in window().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
        region = next(r for r in area.regions if r.type == "WINDOW")
        old = set(bpy.data.objects)
        with bpy.context.temp_override(window=window(), area=area, region=region):
            source = tool.Ifc.get_object(wall)
            for o in bpy.context.selected_objects:
                o.select_set(False)
            source.select_set(True)
            bpy.context.view_layer.objects.active = source
            bpy.ops.bim.override_object_duplicate_move()
        new = [o for o in set(bpy.data.objects) - old if o.type == "MESH"]
        for o in new:                             # worst case: Blender left it out of the local view
            if area.spaces.active.local_view:
                o.local_view_set(area.spaces.active, False)
        window().workspace = start                # before the add-on notices the new piece
        yield 2.5
        if start == floors[1]:
            area = max((a for a in window().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
            check(not any(o.visible_in_viewport_get(area.spaces.active) for o in new), "piece of another storey stays out of this tab")
        window().workspace = target
        yield 2.5
        area = max((a for a in window().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
        ok = bool(new) and all(o.visible_in_viewport_get(area.spaces.active) for o in new)
        check(ok, f"piece created in tab {start.name} shows in tab {target.name} ({len(new)})")
    create()
    yield 4 + expected * 0.8
    check(len(views()) == expected, "running it again does not duplicate tabs")


steps = script()


def tick():
    try:
        return next(steps)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
        failures.append("exception")
    print("RESULT", "FAILED" if failures else "OK", flush=True)
    os._exit(1 if failures else 0)


bpy.app.timers.register(tick, first_interval=2, persistent=True)
