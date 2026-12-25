# SPDX-License-Identifier: GPL-3.0-or-later
"""Tries to break the add-on: damaged projects and things done at a bad moment. One scenario per Blender.

Usage: blender --python check_robust.py -- SCENARIO SAMPLE.ifc OTHER.ifc TEMP_FOLDER
run_tests.py runs them all and also fails a scenario when Blender closes, hangs or prints an error.
"""
import hashlib
import os
import pathlib
import sys
import time
import traceback

import bpy

KEY, ROOM = "arqboom_floor_viewer", "arqboom_room"
scenario, sample, other, temp = sys.argv[sys.argv.index("--") + 1:][:4]
failures = []
SCENARIOS = {}


def define(f):
    SCENARIOS[f.__name__] = f
    return f


def check(ok, text):
    print("PASS" if ok else "FAIL", text, flush=True)
    if not ok:
        failures.append(text)


def window():
    return bpy.context.window_manager.windows[0]


def ifc():
    import bonsai.tool as tool
    return tool.Ifc.get()


def obj_of(entity):
    import bonsai.tool as tool
    return tool.Ifc.get_object(entity)


def views():
    return [w for w in bpy.data.workspaces if w.get(KEY)]


def view(key):
    return next((w for w in views() if w[KEY] == key), None)


def viewport():
    return max((a for a in window().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)


def in_view(operator, *args, **kwargs):
    area = viewport()
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=region):
        return operator(*args, **kwargs)


def load(path):
    bpy.ops.bim.load_project(filepath=path)


def busy():
    name = next((m for m in sys.modules if m.endswith(".arqboom_floor_viewer")), None)
    return bool(name) and sys.modules[name].busy()


def wait(limit=25):
    """Until the add-on finished its work."""
    yield 0.5
    end = time.time() + limit
    while busy() and time.time() < end:
        yield 0.25
    check(not busy(), "the add-on finished its work")
    yield 0.5


def create():
    in_view(bpy.ops.arqboom.create_floor_views, "INVOKE_DEFAULT")


def show(room, isometric=False):
    in_view(bpy.ops.arqboom.show_room, "INVOKE_DEFAULT", room=room.GlobalId, isometric=isometric)


def draw_menus():
    for name in ("ARQBOOM_MT_floors", "ARQBOOM_MT_rooms", "ARQBOOM_MT_isometric"):
        in_view(bpy.ops.wm.call_menu, name=name)
    in_view(bpy.ops.wm.call_menu, name="VIEW3D_MT_object_context_menu")
    in_view(bpy.ops.wm.call_panel, name="ARQBOOM_PT_visibility", keep_open=False)


def still_works():
    """After the trouble, the add-on has to do its normal job again."""
    create()
    yield from wait()
    storeys = {s.GlobalId for s in ifc().by_type("IfcBuildingStorey")}
    check(storeys <= {w[KEY] for w in views()}, "creates the tabs again afterwards")


@define
def hostile_names():
    """Names made to break text handling: code, format fields, line breaks, huge, empty, equal to Blender's own tabs."""
    load(sample)
    yield 1
    f = ifc()
    names = ["{0.__class__.__mro__} %s %n", "BIM", "__import__('os').system('exit 1')\n\n\t", "x" * 5000, "", "💥ação\u202e"]
    for s, n in zip(f.by_type("IfcBuildingStorey"), names):
        s.Name = n
    for s, n in zip(f.by_type("IfcSpace"), names[::-1]):
        s.Name, s.LongName = n, n
    f.by_type("IfcSpace")[-1].Name = f.by_type("IfcSpace")[-1].LongName = None
    create()
    yield from wait()
    check(len(views()) == len(f.by_type("IfcBuildingStorey")) + 1, "one tab per storey")
    check("BIM" in bpy.data.workspaces and not bpy.data.workspaces["BIM"].get(KEY), "Bonsai's BIM tab was not taken over")
    draw_menus()
    yield 1
    show(f.by_type("IfcSpace")[0])
    yield from wait()
    check(window().workspace.get(ROOM) == f.by_type("IfcSpace")[0].GlobalId, "opens a room")


@define
def endless_loops():
    """A damaged IFC in which places contain each other: following them must not hang Blender."""
    load(sample)
    yield 1
    f = ifc()
    spaces = f.by_type("IfcSpace")
    a, b = spaces[0], spaces[1]
    for rel in list(f.by_type("IfcRelAggregates")):
        if a in rel.RelatedObjects or b in rel.RelatedObjects:
            f.remove(rel)
    owner = f.by_type("IfcRelAggregates")[0].OwnerHistory
    f.create_entity("IfcRelAggregates", "0loopaaaaaaaaaaaaaaaaa", owner, None, None, a, [b])
    f.create_entity("IfcRelAggregates", "0loopbbbbbbbbbbbbbbbbb", owner, None, None, b, [a])
    table = f.by_type("IfcFurnishingElement")[0]
    for rel in f.by_type("IfcRelContainedInSpatialStructure"):
        if table in rel.RelatedElements:
            rel.RelatedElements = [e for e in rel.RelatedElements if e != table]
    f.create_entity("IfcRelContainedInSpatialStructure", "0loopccccccccccccccccc", owner, None, None, [table], a)
    yield 0.2
    create()
    yield from wait()
    check(len(views()) > 1, "creates the tabs")
    draw_menus()
    yield 1


@define
def broken_geometry():
    """Rooms without volume, flat, needle-shaped, gigantic or with invalid numbers."""
    from mathutils import Matrix

    load(sample)
    yield 1
    f = ifc()
    create()
    yield from wait()
    rooms = f.by_type("IfcSpace")
    shapes = {
        "without mesh": ([], []),
        "flat": ([(0, 0, 0), (3, 0, 0), (3, 3, 0)], [(0, 1, 2)]),
        "needle": ([(0, 0, 0), (100000, 0, 0), (0, 0.001, 0), (0, 0, 0.001)], [(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)]),
        "gigantic": ([(0, 0, 0), (1e9, 0, 0), (0, 1e9, 0), (0, 0, 1e9)], [(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)]),
        "invalid numbers": ([(float("nan"), 0, 0), (float("inf"), 0, 0), (0, 3, 0), (0, 0, 3)], [(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)]),
    }
    for (name, (vertices, faces)), room in zip(shapes.items(), rooms):
        mesh = bpy.data.meshes.new("broken")
        mesh.from_pydata(vertices, [], faces)
        obj_of(room).data = mesh
        start = time.time()
        show(room)
        yield from wait()
        check(time.time() - start < 15, f"room {name}: answers in {time.time() - start:.1f} s")
        space = viewport().spaces.active
        location = space.region_3d.view_location
        check(all(abs(v) < 1e12 for v in (*location, space.region_3d.view_distance)), f"room {name}: the view keeps a valid position")
        show(room, isometric=True)
        yield from wait()
        location = space.region_3d.view_location
        check(all(abs(v) < 1e12 for v in (*location, space.region_3d.view_distance)), f"room {name}, isometric: the view keeps a valid position")
        draw_menus()
        yield 0.5
    # a piece crushed to nothing, whose matrix cannot be inverted
    wall = obj_of(f.by_type("IfcWall")[0])
    wall.matrix_world = Matrix.Diagonal((0, 0, 0, 1))
    show(rooms[-1])
    yield from wait()
    check(window().workspace.get(ROOM) == rooms[-1].GlobalId, "a good room still opens beside a crushed piece")
    # an open shell with invalid numbers and one with a hole, right where the box cuts
    for i, z in enumerate((float("nan"), 1.0)):
        mesh = bpy.data.meshes.new("shell")
        mesh.from_pydata([(-50, -50, z), (50, -50, 0), (50, 50, 9), (-50, 50, 9)], [], [(0, 1, 2), (0, 2, 3)])
        obj_of(f.by_type("IfcWall")[i + 1]).data = mesh
    show(rooms[-1], isometric=True)
    yield from wait()
    in_view(bpy.ops.arqboom.isometric, turn=True)
    yield 1.5
    check(viewport().spaces.active.region_3d.use_clip_planes, "a good room is still cut beside damaged walls")


@define
def missing_data():
    """No storeys, no rooms, storeys without id, name or height."""
    load(sample)
    yield 1
    f = ifc()
    storeys = f.by_type("IfcBuildingStorey")
    storeys[1].GlobalId = storeys[0].GlobalId
    for s in storeys:
        s.Name = s.LongName = s.Elevation = None
    create()
    yield from wait()
    check(len(views()) >= 2, "repeated ids and empty names: tabs created")
    for e in [*f.by_type("IfcSpace"), *storeys]:
        f.remove(e)
    draw_menus()
    yield 0.5
    create()
    yield from wait()
    check(view("WHOLE") is not None, "without storeys: the whole project tab remains")


@define
def other_project():
    """Another project opened while the tabs of the first one still exist."""
    load(sample)
    yield 1
    create()
    yield from wait()
    room = ifc().by_type("IfcSpace")[0].GlobalId
    show(ifc().by_type("IfcSpace")[0], isometric=True)
    yield from wait()
    load(other)
    yield 3
    for w in list(views()):
        window().workspace = w
        yield 0.5
        if in_view(bpy.ops.arqboom.update_floor_view.poll):
            in_view(bpy.ops.arqboom.update_floor_view)
        yield 0.3
    try:
        in_view(bpy.ops.arqboom.show_room, "INVOKE_DEFAULT", room=room)
        check(False, "a room of the old project is refused")
    except RuntimeError as error:
        check("not found" in str(error), "a room of the old project is refused")
    yield from still_works()


@define
def undo_everything():
    """Ctrl+Z and Ctrl+Shift+Z many times after using the views."""
    load(sample)
    yield 1
    create()
    yield from wait()
    f = ifc()
    show(f.by_type("IfcSpace")[0], isometric=True)
    yield from wait()
    wall = obj_of(next(e for e in f.by_type("IfcWall") if obj_of(e).visible_in_viewport_get(viewport().spaces.active)))
    for o in bpy.context.selected_objects:
        o.select_set(False)
    wall.select_set(True)
    bpy.context.view_layer.objects.active = wall
    in_view(bpy.ops.bim.override_object_duplicate_move)
    yield 1.5
    for direction in (bpy.ops.ed.undo, bpy.ops.ed.redo, bpy.ops.ed.undo):
        for _ in range(12):
            if in_view(direction.poll):
                try:
                    in_view(direction)
                except RuntimeError:
                    break
            yield 0.15
        yield 1.5
    yield from still_works()


@define
def new_file_midway():
    """File > New while the tabs are being created."""
    load(sample)
    yield 1
    create()
    yield 0.8
    bpy.ops.wm.read_homefile(app_template="")
    yield 4
    check(not busy(), "nothing is left running")
    load(sample)
    yield 2
    yield from still_works()


@define
def switched_off_midway():
    """The add-on disabled while it works, then enabled again."""
    name = next(m for m in bpy.context.preferences.addons.keys() if m.endswith("arqboom_floor_viewer"))
    load(sample)
    yield 1
    show(ifc().by_type("IfcSpace")[0], isometric=True)
    yield from wait()
    create()
    yield 0.8
    bpy.ops.preferences.addon_disable(module=name)
    yield 3
    check(not hasattr(bpy.types, "ARQBOOM_MT_floors"), "its menus are gone")
    bpy.ops.preferences.addon_enable(module=name)
    yield 2
    yield from still_works()


@define
def tabs_deleted_midway():
    """The user deletes tabs while others are being created, and the one being shown afterwards."""
    load(sample)
    yield 1
    create()
    for _ in range(40):
        yield 0.1
        if len(views()) >= 2:
            break
    bpy.data.batch_remove([views()[0]]) if window().workspace != views()[0] else None
    yield from wait()
    for w in list(views())[:2]:
        window().workspace = w
        yield 0.5
        with bpy.context.temp_override(window=window(), workspace=w):
            bpy.ops.workspace.delete()
        yield 0.5
    yield from still_works()


@define
def windows_midway():
    """Two windows, one closed while the tabs are being created in it, and a maximised viewport."""
    load(sample)
    yield 1
    bpy.ops.wm.window_new()
    yield 1
    second = bpy.context.window_manager.windows[-1]
    area = max((a for a in second.screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
    with bpy.context.temp_override(window=second, screen=second.screen, area=area):
        bpy.ops.arqboom.create_floor_views("INVOKE_DEFAULT")
    yield 0.8
    with bpy.context.temp_override(window=second):
        bpy.ops.wm.window_close()
    yield 4
    check(len(bpy.context.window_manager.windows) == 1, "the window was closed")
    yield from still_works()
    in_view(bpy.ops.screen.screen_full_area)
    yield 1
    show(ifc().by_type("IfcSpace")[0])
    yield from wait()
    check(window().workspace.get(ROOM) == ifc().by_type("IfcSpace")[0].GlobalId, "opens a room from a maximised viewport")


@define
def edit_mode_midway():
    """Edit mode turned on while the tabs are being created."""
    load(sample)
    yield 1
    cube = bpy.data.objects.new("cube", bpy.data.meshes.new("cube"))
    bpy.context.scene.collection.objects.link(cube)
    yield 1
    create()
    yield 0.8
    bpy.context.view_layer.objects.active = cube
    bpy.ops.object.mode_set(mode="EDIT")
    yield from wait()
    check(bpy.context.mode == "EDIT_MESH", "the user's edit mode is left alone")
    check(not in_view(bpy.ops.arqboom.create_floor_views.poll), "the commands are off in edit mode")
    bpy.ops.object.mode_set(mode="OBJECT")
    yield from still_works()


@define
def nothing_written():
    """The project in memory, the file on disk, the user's selection and the objects stay the same."""
    def state():
        return {o.name: (o.hide_viewport, o.hide_get(), o.select_get(), tuple(map(tuple, o.matrix_world))) for o in bpy.context.view_layer.objects}

    def digest(path):
        return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

    load(sample)
    yield 2
    f = ifc()
    chosen = [obj_of(e) for e in f.by_type("IfcWall")[:3]]
    for o in bpy.context.view_layer.objects:
        o.select_set(o in chosen)
    hidden = obj_of(f.by_type("IfcWall")[4])
    hidden.hide_set(True)
    yield 0.5
    text, disk, before, folder = f.to_string(), digest(sample), state(), sorted(os.listdir(os.path.dirname(sample)))
    create()
    yield from wait()
    for room in f.by_type("IfcSpace")[:3]:
        show(room)
        yield from wait()
        show(room, isometric=True)
        yield from wait()
        in_view(bpy.ops.arqboom.isometric, turn=True)
        yield 1.5
        in_view(bpy.ops.arqboom.toggle_kind, kind="furniture")
        in_view(bpy.ops.arqboom.show_hidden)
    in_view(bpy.ops.arqboom.show_floor)
    draw_menus()
    yield 1
    check(f.to_string() == text, "project in memory unchanged")
    check(digest(sample) == disk, "file on disk unchanged")
    check(state() == before, "objects, selection and hidden pieces unchanged")
    check(sorted(os.listdir(os.path.dirname(sample))) == folder, "no file created beside the project")


@define
def hidden_pieces():
    """Everything hidden, hidden pieces deleted, unknown categories, and choices damaged by something else."""
    load(sample)
    yield 1
    create()
    yield from wait()
    f = ifc()
    window().workspace = view(f.by_type("IfcBuildingStorey")[0].GlobalId)
    yield 0.6

    def seen():
        return [o for o in bpy.data.objects if o.type == "MESH" and o.visible_in_viewport_get(viewport().spaces.active)]

    full = len(seen())
    for o in bpy.context.selected_objects:
        o.select_set(False)
    for o in seen():
        o.select_set(True)
    in_view(bpy.ops.arqboom.hide_selected)
    yield 1.5
    check(not seen() and not bpy.context.selected_objects, "everything hidden: the view is empty and nothing stays selected")
    draw_menus()
    yield 0.5
    in_view(bpy.ops.arqboom.update_floor_view)
    yield 0.5
    check(len(seen()) == full, "updating an empty view brings the pieces back")
    in_view(bpy.ops.arqboom.toggle_kind, kind="does not exist")
    wall = f.by_type("IfcWall")[0]
    obj_of(wall).select_set(True)
    in_view(bpy.ops.arqboom.hide_selected)
    bpy.data.objects.remove(obj_of(wall))
    f.remove(wall)
    draw_menus()
    yield 1.5
    in_view(bpy.ops.arqboom.show_hidden)
    yield 0.5
    check(len(seen()) == full - 1, "a hidden piece that was deleted does no harm")
    show(f.by_type("IfcSpace")[0], isometric=True)
    yield from wait()
    in_view(bpy.ops.arqboom.toggle_kind, kind="walls")
    yield 1.5
    in_view(bpy.ops.arqboom.isometric, turn=True)
    yield 1.5
    check(not any(o.name.startswith("IfcWall") for o in seen()), "walls stay hidden when the isometric view turns")
    load(other)
    yield 2
    yield from still_works()


@define
def saved_blend():
    """The tabs saved in a .blend and opened again, without the project."""
    load(sample)
    yield 1
    create()
    yield from wait()
    show(ifc().by_type("IfcSpace")[0], isometric=True)
    yield from wait()
    path = os.path.join(temp, "saved.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=True)
    yield 3
    draw_menus()
    yield 1
    check(len(views()) > 1, "the tabs came back")
    if ifc() is None:
        load(sample)
        yield 2
    yield from still_works()


@define
def large_building():
    """Thousands of rooms: the menu has to open quickly."""
    load(sample)
    yield 1
    f = ifc()
    storey = f.by_type("IfcBuildingStorey")[0]
    rel = next(r for r in f.by_type("IfcRelAggregates") if r.RelatingObject == storey)
    import ifcopenshell.guid
    extra = [f.create_entity("IfcSpace", ifcopenshell.guid.new(), None, f"room {i}") for i in range(5000)]
    rel.RelatedObjects = [*rel.RelatedObjects, *extra]
    start = time.time()
    draw_menus()
    yield 0.1
    check(time.time() - start < 2, f"menus with 5000 rooms open in {time.time() - start:.1f} s")
    create()
    yield from wait()
    window().workspace = view(storey.GlobalId)
    yield 0.5
    start = time.time()
    draw_menus()
    yield 0.1
    check(time.time() - start < 2, f"menus in the tab of a storey with 5000 rooms open in {time.time() - start:.1f} s")


def isolates(room, isometric=False):
    """Opens the room and checks that its tab shows only the room, in its place."""
    show(room, isometric)
    yield from wait()
    workspace, space = window().workspace, viewport().spaces.active
    names = [o for o in bpy.data.objects if o.type == "MESH" and o.visible_in_viewport_get(space)]
    check(workspace.get(ROOM) == room.GlobalId and bool(space.local_view), f"{room.Name}: isolated")
    return {o.name for o in names}


@define
def display_modes():
    """Views built, cut and changed in every display mode of the viewport."""
    load(sample)
    yield 1
    create()
    yield from wait()
    f, wanted = ifc(), None
    room = f.by_type("IfcSpace")[0]
    for mode in ("SOLID", "WIREFRAME", "MATERIAL", "RENDERED"):
        for flat in (False, True):
            if window().workspace.get(ROOM):
                in_view(bpy.ops.arqboom.show_floor)
            viewport().spaces.active.shading.type = mode
            yield 0.5
            seen = yield from isolates(room, flat)
            if not flat:
                wanted = wanted or seen
                check(seen == wanted and len(seen) > 0, f"{mode}: the same {len(seen)} pieces as in Solid")
                check(viewport().spaces.active.shading.type == mode, f"{mode}: the display mode is kept")
        in_view(bpy.ops.arqboom.show_floor)
        check(viewport().spaces.active.shading.type == mode, f"{mode}: given back after the isometric view")
        in_view(bpy.ops.arqboom.toggle_kind, kind="walls")
        in_view(bpy.ops.arqboom.toggle_kind, kind="walls")
        in_view(bpy.ops.arqboom.update_floor_view)
        check(bool(viewport().spaces.active.local_view), f"{mode}: hiding and updating the floor works")
        yield 0.5


@define
def undo_hidden_rooms():
    """After an undo, Blender can leave the rooms, which Bonsai hides, at the origin."""
    load(sample)
    yield 1
    create()
    yield from wait()
    index = len(ifc().by_type("IfcSpace")) - 1
    before = []
    for flat in (False, True):
        before.append((yield from isolates(ifc().by_type("IfcSpace")[index], flat)))
    in_view(bpy.ops.arqboom.show_floor)
    for o in bpy.context.selected_objects:
        o.select_set(False)
    wall = next(o for o in bpy.data.objects if o.name.startswith("IfcWall") and o.visible_in_viewport_get(viewport().spaces.active))
    wall.select_set(True)
    bpy.context.view_layer.objects.active = wall

    def edit(operator, **kwargs):
        with bpy.context.temp_override(window=window()):
            if operator.poll():
                operator(**kwargs)

    for step in "abc":
        edit(bpy.ops.ed.undo_push, message=step)
    for operator in (bpy.ops.ed.undo, bpy.ops.ed.undo, bpy.ops.ed.redo):
        edit(operator)
        yield 0.5
    edit(bpy.ops.bim.override_object_duplicate_move)
    yield 0.5
    edit(bpy.ops.ed.undo_push, message="d")
    edit(bpy.ops.ed.undo)
    yield 0.5
    rooms = [obj_of(e) for e in ifc().by_type("IfcSpace")]
    lost = sum((o.matrix_world.translation - o.matrix_basis.translation).length > 0.01 for o in rooms)
    check(lost > 0, f"{lost} of {len(rooms)} rooms left at the origin")
    after = []
    for flat in (False, True):
        after.append((yield from isolates(ifc().by_type("IfcSpace")[index], flat)))
    for flat, old, new in zip((False, True), before, after):
        missing = old - new
        check(not missing and len(new) <= len(old) + 1, f"isometric {flat}: the same {len(old)} pieces as before, missing {missing or 0}")


def main():
    bpy.context.preferences.view.show_splash = False
    yield 0.5
    yield from SCENARIOS[scenario]()


steps = main()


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
