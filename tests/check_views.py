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


def busy():
    """The add-on is still working."""
    return next(m for n, m in sys.modules.items() if n.endswith("." + KEY)).busy()


def viewport():
    return max((a for a in window().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)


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
    # the tabs are copied from the BIM tab: divide its 3D viewport to check that each tab gets a single one
    window().workspace = bpy.data.workspaces["BIM"]
    yield 0.6
    with bpy.context.temp_override(window=window(), screen=window().screen, area=viewport()):
        bpy.ops.screen.area_split(direction="VERTICAL", factor=0.5)
    yield 0.6
    with bpy.context.temp_override(window=window(), screen=window().screen, area=viewport()):
        bpy.ops.screen.area_split(direction="HORIZONTAL", factor=0.5)
    yield 0.6
    create()
    for _ in range(200):
        if len(views()) == expected and window().workspace.get(KEY) == "WHOLE":
            break
        yield 0.3
    while busy():
        yield 0.25
    yield 1
    print("tabs", [w.name for w in bpy.data.workspaces])
    check(len(views()) == expected, f"{expected} tabs created, {len(views())} found")
    for i, w in enumerate(views()):
        window().workspace = w
        yield 0.6
        area = max((a for a in window().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
        space = area.spaces.active
        count = sum(a.type == "VIEW_3D" for a in window().screen.areas)
        check(count == 1, f"{w.name}: {count} 3D viewport")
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
    # rooms, starting from the whole project tab
    window().workspace = next(w for w in views() if w[KEY] == "WHOLE")
    yield 0.6
    open_storeys = {w[KEY] for w in views()}
    rooms = [r for r in ifc.by_type("IfcSpace") if util.get_aggregate(r).GlobalId in open_storeys][:16]
    for i, room in enumerate(rooms):
        storey = util.get_aggregate(room)
        with bpy.context.temp_override(window=window()):
            bpy.ops.arqboom.show_room("EXEC_DEFAULT", room=room.GlobalId)
        for _ in range(60):                       # up to 15 s
            yield 0.25
            if not busy():
                break
        yield 0.5
        label = f"{storey.Name} / {room.LongName or room.Name}"
        check(window().workspace.get(KEY) == storey.GlobalId and window().workspace.get("arqboom_room") == room.GlobalId, f"{label}: opens in the tab of its storey")
        space = viewport().spaces.active
        shown = [e for o in bpy.data.objects if o.type == "MESH" and (e := tool.Ifc.get_entity(o)) and o.visible_in_viewport_get(space)]
        names = sorted(e.Name or "" for e in shown)
        print("ROOM", label, len(names), names, flush=True)
        check(bool(shown) and {util.get_container(e) for e in shown} == {storey}, f"{label}: {len(shown)} pieces of its storey")
        if room.LongName == "Bedroom":
            check(names == ["Bed", "North wall", "Partition", "Slab", "South wall", "West wall"], f"{label}: the right pieces")
        elif room.LongName == "Living room":
            check(names == ["East wall", "North wall", "Partition", "Slab", "South wall", "Table"], f"{label}: the right pieces")
        shot(f"room{i}")
    # the first room as an isometric cutaway, from each corner, and back
    if rooms:
        with bpy.context.temp_override(window=window()):
            bpy.ops.arqboom.show_room("EXEC_DEFAULT", room=rooms[0].GlobalId)
        yield 0.5
        while busy():
            yield 0.25
        yield 0.5
        addon = next(m for n, m in sys.modules.items() if n.endswith("." + KEY))

        def isometric(**options):
            with bpy.context.temp_override(window=window()):
                bpy.ops.arqboom.isometric("EXEC_DEFAULT", **options)

        def seen():
            space = viewport().spaces.active
            return {o.name for o in bpy.data.objects if o.type == "MESH" and tool.Ifc.get_entity(o) and o.visible_in_viewport_get(space)}

        def look():
            shading, overlay = viewport().spaces.active.shading, viewport().spaces.active.overlay
            return (shading.type, shading.light, shading.color_type, shading.background_type, tuple(shading.background_color), shading.show_cavity,
                    overlay.show_wireframes, round(overlay.wireframe_threshold, 3), overlay.show_floor, overlay.show_cursor)

        everything, normal = seen(), look()
        walls = {o for o in everything if o.startswith("IfcWall")}
        isometric()
        yield 0.6
        first = window().workspace["arqboom_corner"]
        for turn in range(4):
            cut = addon.cutaway.cuts[window().workspace.session_uid]
            view = viewport().spaces.active.region_3d
            check(view.view_perspective == "ORTHO" and view.use_clip_planes and look() != normal, f"isometric, corner {turn + 1}: parallel view, cut and drawn")
            check(seen() < everything and seen() & walls, f"isometric, corner {turn + 1}: {len(walls - seen())} of {len(walls)} walls out of the way")
            top = [side for side in cut.sides if side[0].z > 0.9 and side[2]]
            fronts = [side for side in cut.sides if side[0].dot(cut.box.viewer) > 0.1 and side[2]]
            check(len(top) == 1 and len(fronts) == 2, f"isometric, corner {turn + 1}: cuts filled on the top and on the 2 sides in front")
            shot(f"iso{turn}")
            isometric(turn=True)
            yield 0.6
        check(window().workspace["arqboom_corner"] == first, "isometric: 4 turns come back to the first corner")
        cut = addon.cutaway.cuts[window().workspace.session_uid]
        old = cut.signature
        moved = bpy.data.objects[next(iter(seen() & walls))]
        moved.location.z -= 0.3
        yield 2.5
        check(cut.signature != old, "isometric: the filled cut follows a wall that was moved")
        moved.location.z += 0.3
        isometric()
        yield 0.6
        check(seen() == everything and look() == normal and not viewport().spaces.active.region_3d.use_clip_planes, "isometric off: the room and the display settings are back")
        isometric()
        yield 0.6
        inside = len(everything)
        with bpy.context.temp_override(window=window()):
            bpy.ops.arqboom.show_floor()
        yield 0.6
        whole = sum(o.type == "MESH" and o.visible_in_viewport_get(viewport().spaces.active) for o in bpy.data.objects)
        for w in views():                         # the next checks need the whole floors
            window().workspace = w
            yield 0.6
            if w.get("arqboom_room"):
                with bpy.context.temp_override(window=window()):
                    bpy.ops.arqboom.show_floor()
        check(look() == normal and not addon.cutaway.cuts, "back to floor from the isometric view: display settings are back")
        check(whole > inside and not any(w.get("arqboom_room") for w in views()), f"back to floor: {inside} -> {whole} pieces")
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
    yield 1
    while busy():
        yield 0.25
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
