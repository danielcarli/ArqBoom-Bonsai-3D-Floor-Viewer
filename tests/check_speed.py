# SPDX-License-Identifier: GPL-3.0-or-later
"""Measures how long the add-on keeps Blender busy. Usage: blender --python check_speed.py -- PROJECT.ifc"""
import os
import sys
import time
import traceback

import bpy

KEY = "arqboom_floor_viewer"
path = sys.argv[sys.argv.index("--") + 1]
failures = []


def check(seconds, limit, text):
    ok = seconds <= limit
    print("PASS" if ok else "FAIL", f"{text}: {seconds * 1000:.1f} ms (limit {limit * 1000:.0f} ms)", flush=True)
    if not ok:
        failures.append(text)


def timed(function, *args, times=1):
    """Shortest of several runs, so that other programs on the computer do not count."""
    best = float("inf")
    for _ in range(times):
        start = time.perf_counter()
        function(*args)
        best = min(best, time.perf_counter() - start)
    return best


def script():
    import bonsai.tool as tool

    addon = next(m for n, m in sys.modules.items() if n.endswith("." + KEY))
    bpy.context.preferences.view.show_splash = False
    bpy.ops.bim.load_project(filepath=path)
    yield 2
    window = bpy.context.window_manager.windows[0]        # opening a project replaces the windows
    print("INFO", len(bpy.data.objects), "objects in Blender", flush=True)
    check(timed(addon.add_new_objects, times=5), 0.02, "check made every second, before the tabs exist")
    # each step of the work, as the timer runs it
    longest, total, original = 0, 0, addon.Job.advance

    def measured(job):
        nonlocal longest, total
        start = time.perf_counter()
        try:
            return original(job)
        finally:
            longest = max(longest, time.perf_counter() - start)
            total += time.perf_counter() - start

    addon.Job.advance = measured
    start = time.perf_counter()
    with bpy.context.temp_override(window=window):
        bpy.ops.arqboom.create_floor_views()
    while addon.busy():
        yield 0.1
    tabs = [w for w in bpy.data.workspaces if w.get(KEY)]
    # the rest of the wait is Blender drawing the screen, which depends on the graphics card
    print("INFO", f"{len(tabs)} tabs ready in {time.perf_counter() - start:.1f} s, drawing included", flush=True)
    check(total / len(tabs), 1, "add-on's own work for each tab")
    check(longest, 1, "longest pause while creating the tabs")
    check(timed(addon.add_new_objects, times=5), 0.02, "check made every second, with the tabs")
    check(timed(addon.rooms_by_storey, tool, times=3), 0.1, "opening the Rooms menu")
    rooms = [r for _, group in addon.rooms_by_storey(tool) for r in group][:16]
    for isometric in (False, True):
        worst = 0
        for room in rooms:
            longest = 0
            with bpy.context.temp_override(window=window):
                bpy.ops.arqboom.show_room(room=room.GlobalId, isometric=isometric)
            while addon.busy():
                yield 0.1
            worst = max(worst, longest)
        check(worst, 2 if isometric else 1, f"slowest of {len(rooms)} rooms to " + ("show as an isometric cutaway" if isometric else "isolate"))
    check(timed(addon.add_new_objects, times=5), 0.02, "check made every second, with an isometric view open")
    # the floor with the most pieces
    window.workspace = max((w for w in tabs if w[KEY] != "WHOLE"), key=lambda w: sum(addon.present.get(w.session_uid, {}).values()))
    yield 1
    if window.workspace.get(addon.ROOM):
        with bpy.context.temp_override(window=window):
            bpy.ops.arqboom.show_floor()
        yield 1
    check(timed(addon.add_new_objects, times=5), 0.02, "check made every second, with a floor open")
    with bpy.context.temp_override(window=window, area=addon.view_area([window.screen])):
        check(timed(lambda: bpy.ops.arqboom.toggle_kind(kind="furniture"), times=2), 1, "hiding or showing a category")
    # a new piece in the project
    obj = bpy.data.objects.new("new", bpy.data.meshes.new("new"))
    bpy.context.scene.collection.objects.link(obj)
    check(timed(addon.add_new_objects), 0.1, "taking in a new piece")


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
