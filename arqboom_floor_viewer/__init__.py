# SPDX-FileCopyrightText: 2026 ArqBoom
# SPDX-License-Identifier: GPL-3.0-or-later
"""ArqBoom Bonsai 3D Floor Viewer: one Blender tab (workspace) per storey of the IFC project open in Bonsai,
and a menu that isolates each room in the tab of its storey.

Each tab uses Blender's local view. There is a single model, so an edit made in one tab shows in all of them.
Nothing is written to the IFC file.
"""
from math import ceil, radians

import bpy
from bpy.app.translations import pgettext_iface as iface_, pgettext_rpt as rpt_
from mathutils import Euler, Vector
from mathutils.bvhtree import BVHTree

KEY = "arqboom_floor_viewer"      # custom property of our workspaces: storey GlobalId, or WHOLE
ROOM = "arqboom_room"             # custom property: GlobalId of the room (IfcSpace) shown in the tab, if any
WHOLE = "WHOLE"
MAX_LOCAL_VIEWS = 16              # Blender's limit of local views open at the same time
MIN_STOREY_HEIGHT = 1.5           # m; closer levels (split level, slab level) are not "the storey above"
CROSSING = 0.5                    # m a piece may rise past the storey above and still be shown
CROSSING_TOP = 1.2                # m, same, when the storey above is the last one (usually the roof)
ROOM_REACH = 0.3                  # m from the face of the room to the wall or floor that encloses it
ROOM_FINISH = 0.08                # m, same, for wall and floor finishes, so that the next room's are left out
MAX_ROOMS_LISTED = 60             # above this, the menu lists only the rooms of the open tab's storey
STAIRS = ("IfcStair", "IfcStairFlight", "IfcRamp", "IfcRampFlight", "IfcRailing")
# pieces that belong to a room just by touching it; the volume of a room often stops at the stairs
ENCLOSING = ("IfcWall", "IfcSlab", "IfcWindow", "IfcDoor", "IfcCurtainWall", "IfcPlate", "IfcMember", "IfcColumn", "IfcBeam", *STAIRS)

known_objects = set()
pending = {}                      # new piece: storey tabs still to be told about it


def bonsai_tool():
    """Bonsai's tool module, or None when Bonsai is missing or no project is open."""
    try:
        import bonsai.tool as tool
    except ImportError:
        return None
    return tool if tool.Ifc.get() else None


class Storeys:
    """Storeys of the open project, from the lowest to the highest, and which of them shows each object."""

    def __init__(self, tool):
        import ifcopenshell.util.unit

        self.tool = tool
        ifc = tool.Ifc.get()
        scale = ifcopenshell.util.unit.calculate_unit_scale(ifc)
        levels = []
        for storey in ifc.by_type("IfcBuildingStorey"):
            obj = tool.Ifc.get_object(storey)
            # the object already is in metres and in Blender's coordinates, even in a georeferenced project
            z = obj.matrix_world.translation.z if obj else (storey.Elevation or 0) * scale
            levels.append((z, storey))
        levels.sort(key=lambda level: level[0])
        self.heights = {storey.GlobalId: z for z, storey in levels}
        self.names = {storey.GlobalId: storey.Name or storey.LongName or iface_("Unnamed storey") for _, storey in levels}

    def of(self, obj):
        """GlobalId of the storey that shows the object, or None when no storey view should show it."""
        import ifcopenshell.util.element as util

        if obj.type != "MESH":
            return None
        element = self.tool.Ifc.get_entity(obj)
        if element is None or not element.is_a("IfcElement"):
            return None
        if any(element.is_a(c) for c in ("IfcFeatureElement", "IfcRoof", "IfcGeographicElement")):
            return None
        predefined = util.get_predefined_type(element)
        if (element.is_a("IfcCovering") and predefined == "CEILING") or (element.is_a("IfcSlab") and predefined == "ROOF"):
            return None
        whole = util.get_aggregate(element)
        if whole is not None and whole.is_a("IfcRoof"):
            return None
        container = util.get_container(element)
        while container is not None and not container.is_a("IfcBuildingStorey"):
            container = util.get_aggregate(container)
        if container is None or container.GlobalId not in self.heights:
            return None
        # a piece that goes on to the storey above (chimney, riser, tall column) would cover the view
        base = self.heights[container.GlobalId]
        above = [z for z in self.heights.values() if z >= base + MIN_STOREY_HEIGHT]
        if above and not element.is_a("IfcWall"):
            top = max((obj.matrix_world @ Vector(corner)).z for corner in obj.bound_box)
            if top > above[0] + (CROSSING if len(above) > 1 else CROSSING_TOP):
                return None
        return container.GlobalId


class Room:
    """The volume of an IfcSpace, to find out which pieces make up the room."""

    def __init__(self, obj):
        mesh, matrix = obj.data, obj.matrix_world
        mesh.calc_loop_triangles()
        self.points = [matrix @ v.co for v in mesh.vertices]
        triangles = [tuple(t.vertices) for t in mesh.loop_triangles]
        self.low = Vector([min(p[i] for p in self.points) for i in range(3)])
        self.high = Vector([max(p[i] for p in self.points) for i in range(3)])
        self.tree = BVHTree.FromPolygons(self.points, triangles)
        corners = [[self.points[i] for i in t] for t in triangles]
        volume = sum(a.dot(b.cross(c)) for a, b, c in corners)
        self.samples = self.sample(corners, 1 if volume >= 0 else -1)

    @staticmethod
    def sample(corners, sign):
        """Points spread over the sides and the floor of the room, each with its outward direction."""
        faces = []
        for a, b, c in corners:
            cross = (b - a).cross(c - a) * sign
            if cross.length > 1e-6 and cross.normalized().z < 0.5:
                faces.append((a, b, c, cross.normalized(), cross.length / 2))
        spacing = max(0.2, (sum(f[4] for f in faces) / 1500) ** 0.5)
        samples = []
        for a, b, c, normal, _ in faces:
            n = max(2, ceil(max((b - a).length, (c - a).length, (c - b).length) / spacing))
            for i in range(n):
                for j in range(n - i):
                    u, v = (i + 1 / 3) / n, (j + 1 / 3) / n
                    samples.append((a + (b - a) * u + (c - a) * v, normal))
        return samples

    def contains(self, point):
        nearest = self.tree.find_nearest(point)
        if nearest[0] is not None and nearest[3] < 0.05:
            return True
        direction, hits, start = Vector((0.0137, 0.0071, 1)).normalized(), 0, point
        while hits < 100:
            hit = self.tree.ray_cast(start, direction)[0]
            if hit is None:
                break
            hits, start = hits + 1, hit + direction * 1e-4
        return hits % 2 == 1

    def includes(self, obj, element):
        box = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
        if any(max(p[i] for p in box) < self.low[i] - ROOM_REACH or min(p[i] for p in box) > self.high[i] + ROOM_REACH for i in range(3)):
            return False
        finish = element.is_a("IfcCovering")
        if finish or any(element.is_a(c) for c in ENCLOSING):
            reach, inverse = ROOM_FINISH if finish else ROOM_REACH, obj.matrix_world.inverted()
            turn = inverse.to_3x3()
            for point, normal in self.samples:
                if obj.ray_cast(inverse @ (point - normal * 0.05), turn @ normal, distance=reach + 0.05)[0]:
                    return True
        vertices = obj.data.vertices
        chosen = [obj.matrix_world @ vertices[i].co for i in range(0, len(vertices), max(1, len(vertices) // 150))]
        # stairs and railings run on into other rooms, so a small part of them is enough
        share = 0.05 if any(element.is_a(c) for c in STAIRS) else 0.25
        return bool(chosen) and sum(self.contains(p) for p in chosen) >= share * len(chosen)


def room_label(space):
    """Name and long name, as in "101 Kitchen", without repeating them."""
    names = [n for n in (space.Name, space.LongName) if n]
    return " ".join(dict.fromkeys(names)) or iface_("Unnamed room")


def rooms_by_storey(tool):
    """[(storey, [rooms])] from the lowest storey to the highest; storeys without rooms are left out."""
    import ifcopenshell.util.element as util

    found = {}
    for space in tool.Ifc.get().by_type("IfcSpace"):
        parent = util.get_aggregate(space) or util.get_container(space)
        while parent is not None and not parent.is_a("IfcBuildingStorey"):
            parent = util.get_aggregate(parent)
        if parent is not None:
            found.setdefault(parent.GlobalId, (parent, []))[1].append(space)
    order = Storeys(tool).heights if found else {}
    return [(found[key][0], sorted(found[key][1], key=room_label)) for key in order if key in found]


def find_room(tool, guid):
    return next((s for s in tool.Ifc.get().by_type("IfcSpace") if s.GlobalId == guid), None)


def frame(area, region, points):
    """Point the 3D viewport at the points, just far enough to fit them all."""
    space = area.spaces.active
    view = space.region_3d
    turn = view.view_rotation.to_matrix()
    centre = sum(points, Vector()) / len(points)
    slope = 36 / space.lens                       # Blender's viewport sensor is 72 mm wide on the longer side
    longer = max(region.width, region.height)
    limits = slope * region.width / longer, slope * region.height / longer
    local = [turn.transposed() @ (p - centre) for p in points]
    distance = max(p.z + abs(p[i]) / limits[i] for p in local for i in (0, 1))
    view.view_location, view.view_distance = centre, distance * 1.12


def view_area(screens):
    """The largest 3D viewport of the screens."""
    areas = [a for s in screens for a in s.areas if a.type == "VIEW_3D"]
    return max(areas, key=lambda a: a.width * a.height, default=None)


def find_view(key):
    return next((w for w in bpy.data.workspaces if w.get(KEY) == key), None)


def free_local_views(everything=False):
    """Local views still available, counting the ones in our own tabs only if everything is True."""
    used = sum(
        1
        for w in bpy.data.workspaces if everything or not w.get(KEY)
        for s in w.screens for a in s.areas if a.type == "VIEW_3D" and a.spaces.active.local_view
    )
    return max(0, MAX_LOCAL_VIEWS - used)


def build_view(window, storeys):
    """Isolate the room or the storey of the window's current tab. Returns False when there is nothing to show."""
    workspace, tool = window.workspace, storeys.tool
    key, area = workspace.get(KEY), view_area([window.screen])
    if area is None or key is None:
        return False
    space = area.spaces.active
    region = next(r for r in area.regions if r.type == "WINDOW")
    layer = window.view_layer
    room = None
    if workspace.get(ROOM):
        entity = find_room(tool, workspace[ROOM])
        obj = tool.Ifc.get_object(entity) if entity else None
        if obj is None or obj.type != "MESH" or not obj.data.polygons:
            del workspace[ROOM]
            return False
        room = Room(obj)
    selected, active = [o for o in layer.objects if o.select_get()], layer.objects.active
    with bpy.context.temp_override(window=window, area=area, region=region, space_data=space):
        if bpy.context.mode != "OBJECT":
            return False
        if space.region_quadviews:
            bpy.ops.screen.region_quadview()
        if space.local_view:
            bpy.ops.view3d.localview(frame_selected=False)
        targets = [o for o in layer.objects if o.visible_get() and (key == WHOLE or storeys.of(o) == key)]
        if room:
            targets = [o for o in targets if room.includes(o, tool.Ifc.get_entity(o))]
        for o in selected:
            o.select_set(False)
        for o in targets:
            o.select_set(True)
        try:
            space.region_3d.view_perspective = "PERSP"
            angles = (62, 0, -28) if key == WHOLE else (32, 0, 0) if room else (38, 0, 0)
            space.region_3d.view_rotation = Euler([radians(a) for a in angles]).to_quaternion()
            if targets:
                if key != WHOLE:
                    bpy.ops.view3d.localview(frame_selected=False)
                if room:
                    frame(area, region, room.points)
                else:
                    bpy.ops.view3d.view_selected(use_all_regions=False)
        except RuntimeError as error:             # e.g. too many local views open
            print("ArqBoom Floor Viewer:", error)
            return False
        finally:
            for o in targets:
                o.select_set(False)
            for o in selected:
                o.select_set(True)
            layer.objects.active = active
    return bool(targets)


def join_viewports(window):
    """Join two neighbouring 3D viewports of the window (a tab copied from a divided screen). False if there are none."""
    areas = [a for a in window.screen.areas if a.type == "VIEW_3D"]
    for a in areas:
        for b in areas:
            beside = a.y == b.y and a.height == b.height and 0 < b.x - (a.x + a.width) < 10
            above = a.x == b.x and a.width == b.width and 0 < b.y - (a.y + a.height) < 10
            if beside or above:
                count = len(window.screen.areas)
                centres = [(v.x + v.width // 2, v.y + v.height // 2) for v in (a, b)]
                with bpy.context.temp_override(window=window, screen=window.screen, area=a):
                    bpy.ops.screen.area_join(source_xy=centres[0], target_xy=centres[1])
                return len(window.screen.areas) < count
    return False


class TabBuilder:
    """Opens the tabs of the keys in self.queue one after the other, creating the missing ones, then calls finish().

    A change of tab only takes effect on the next redraw, hence one step per timer tick.
    """

    def start(self, context, keys):
        self.queue = keys
        own = [w for w in bpy.data.workspaces if w.get(KEY)]
        others = [w for w in (bpy.data.workspaces.get("BIM"), context.workspace, *bpy.data.workspaces) if w and w not in own]
        self.base = next((w for w in others if view_area(w.screens)), None)
        if self.base is None:
            self.report({"ERROR"}, rpt_("No tab with a 3D viewport was found"))
            return {"CANCELLED"}
        self.window, self.step, self.waited = context.window, 0, 0
        self.timer = context.window_manager.event_timer_add(0.15, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"RUNNING_MODAL"}
        window = self.window
        if not self.queue:
            context.window_manager.event_timer_remove(self.timer)
            self.finish(context)
            return {"FINISHED"}
        self.waited += 1
        if self.waited > 100:                     # about 15 s without finishing one tab
            context.window_manager.event_timer_remove(self.timer)
            self.report({"ERROR"}, rpt_("Blender did not switch tabs, please try again"))
            return {"CANCELLED"}
        key = self.queue[0]
        if self.step == 0:
            view = find_view(key)
            window.workspace = view or self.base
            self.step = 4 if view else 1
        elif self.step == 1:
            if context.workspace == self.base:
                self.before = set(bpy.data.workspaces)
                bpy.ops.workspace.duplicate()
                self.step = 2
        elif self.step == 2:
            created = set(bpy.data.workspaces) - self.before
            if created:
                view = created.pop()
                view[KEY] = key
                if ROOM in view:
                    del view[ROOM]
                view.name = iface_("Whole project") if key == WHOLE else self.storeys.names[key]
                window.workspace = view
                self.step = 3
        elif window.workspace.get(KEY) == key:
            if self.step == 3 and join_viewports(window):   # one pair per tick
                return {"RUNNING_MODAL"}
            self.ready(key)
            self.queue.pop(0)
            self.step = self.waited = 0
        return {"RUNNING_MODAL"}


class ARQBOOM_OT_create_floor_views(TabBuilder, bpy.types.Operator):
    bl_idname = "arqboom.create_floor_views"
    bl_label = "Create Floor Views"
    bl_description = "Create one tab for the whole project and one for each storey of the open project"

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and bonsai_tool() is not None

    def execute(self, context):
        self.storeys, self.empty = Storeys(bonsai_tool()), []
        keys = list(self.storeys.names)
        self.skipped = len(keys) - free_local_views()
        if self.skipped > 0:
            keys = keys[:-self.skipped]
        return self.start(context, keys[::-1] + [WHOLE])    # backwards: each finished tab goes to the front of the list

    def ready(self, key):
        if ROOM in self.window.workspace:
            del self.window.workspace[ROOM]
        if not build_view(self.window, self.storeys) and key != WHOLE:
            self.empty.append(self.storeys.names[key])
        bpy.ops.workspace.reorder_to_front()

    def finish(self, context):
        if self.skipped > 0:
            self.report({"WARNING"}, rpt_("Blender allows 16 isolated views at a time: {} storeys were left out").format(self.skipped))
        elif self.empty:
            self.report({"WARNING"}, rpt_("Storeys with nothing to show: {}").format(", ".join(self.empty)))
        else:
            self.report({"INFO"}, rpt_("Floor views ready: click the tabs at the top of the window"))
        names = [w.name for key in (WHOLE, *self.storeys.names) if (w := find_view(key))]

        def draw(popup, _context):
            popup.layout.label(text=iface_("Click a tab in the top row of the window, beside the Help menu:"), translate=False)
            for name in names[:8]:
                popup.layout.label(text=name, icon="WORKSPACE", translate=False)
            if len(names) > 8:
                popup.layout.label(text="...", translate=False)
            popup.layout.separator()
            popup.layout.label(text=iface_("To see a single room, use the Rooms menu, beside Floors"), icon="HOME", translate=False)

        context.window_manager.popup_menu(draw, title=iface_("Floor views ready"), icon="CHECKMARK")


class ARQBOOM_OT_show_room(TabBuilder, bpy.types.Operator):
    bl_idname = "arqboom.show_room"
    bl_label = "Show Room"
    bl_description = "Show only this room, in the tab of its floor"

    room: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and bonsai_tool() is not None

    def execute(self, context):
        tool = bonsai_tool()
        key = next((storey.GlobalId for storey, rooms in rooms_by_storey(tool) if any(r.GlobalId == self.room for r in rooms)), None)
        if key is None:
            self.report({"ERROR"}, rpt_("This room was not found in the open project"))
            return {"CANCELLED"}
        if find_view(key) is None and not free_local_views(everything=True):
            self.report({"ERROR"}, rpt_("Blender allows 16 isolated views at a time: close a floor tab and try again"))
            return {"CANCELLED"}
        self.storeys, self.shown = Storeys(tool), False
        return self.start(context, [key])

    def ready(self, key):
        self.window.workspace[ROOM] = self.room
        self.shown = build_view(self.window, self.storeys)
        if not self.shown:                        # never leave an empty tab behind
            self.window.workspace.pop(ROOM, None)
            build_view(self.window, self.storeys)

    def finish(self, context):
        if self.shown:
            self.report({"INFO"}, rpt_("To see the whole floor again, click Back to Floor, beside the Rooms menu"))
        else:
            self.report({"WARNING"}, rpt_("This room has no volume or no pieces to show in the project"))


class ARQBOOM_OT_show_floor(bpy.types.Operator):
    bl_idname = "arqboom.show_floor"
    bl_label = "Back to Floor"
    bl_description = "Show the whole floor again in this tab"

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and context.workspace.get(ROOM) is not None and bonsai_tool() is not None

    def execute(self, context):
        del context.workspace[ROOM]
        build_view(context.window, Storeys(bonsai_tool()))
        return {"FINISHED"}


class ARQBOOM_OT_update_floor_view(bpy.types.Operator):
    bl_idname = "arqboom.update_floor_view"
    bl_label = "Update This View"
    bl_description = "Build the view of this tab again"

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and context.workspace.get(KEY) is not None and bonsai_tool() is not None

    def execute(self, context):
        if not build_view(context.window, Storeys(bonsai_tool())):
            self.report({"WARNING"}, rpt_("This view has nothing to show in the open project"))
        return {"FINISHED"}


class ARQBOOM_MT_floors(bpy.types.Menu):
    bl_idname = "ARQBOOM_MT_floors"
    bl_label = "Floors"

    def draw(self, context):
        if bonsai_tool() is None:
            self.layout.label(text="Open a project first: File > Open IFC Project")
            return
        self.layout.operator("arqboom.create_floor_views", icon="WORKSPACE")
        self.layout.operator("arqboom.update_floor_view", icon="FILE_REFRESH")


class ARQBOOM_MT_rooms(bpy.types.Menu):
    bl_idname = "ARQBOOM_MT_rooms"
    bl_label = "Rooms"

    def draw(self, context):
        layout, tool = self.layout, bonsai_tool()
        if tool is None:
            layout.label(text="Open a project first: File > Open IFC Project")
            return
        if context.workspace.get(ROOM):
            layout.operator("arqboom.show_floor", icon="LOOP_BACK")
            layout.separator()
        groups = rooms_by_storey(tool)
        if not groups:
            layout.label(text="This project has no rooms (IfcSpace)", icon="INFO")
            layout.label(text="Create them in Bonsai, one space per room, and open this menu again")
            return
        if sum(len(rooms) for _, rooms in groups) > MAX_ROOMS_LISTED:
            groups = [g for g in groups if g[0].GlobalId == context.workspace.get(KEY)]
            if not groups:
                layout.label(text="Open the tab of a floor to list its rooms", icon="INFO")
                return
        for i, (storey, rooms) in enumerate(groups):
            if i:
                layout.separator()
            layout.label(text=storey.Name or storey.LongName or iface_("Unnamed storey"), icon="WORKSPACE", translate=False)
            for room in rooms:
                shown = context.workspace.get(ROOM) == room.GlobalId
                icon = "RADIOBUT_ON" if shown else "RADIOBUT_OFF"
                layout.operator("arqboom.show_room", text=room_label(room), icon=icon, translate=False).room = room.GlobalId


def draw_menu(self, context):
    self.layout.menu("ARQBOOM_MT_floors")
    self.layout.menu("ARQBOOM_MT_rooms")
    if context.workspace.get(ROOM):
        self.layout.operator("arqboom.show_floor", icon="LOOP_BACK")


def add_new_objects():
    """Show a piece created now in the tab of its storey, and only there.

    Blender leaves a new object out of the other local views, or puts it in all of them, depending on the tab
    where it was created. Object.local_view_set crashes Blender when the viewport is not on screen, so each tab
    is only brought up to date while it is open; until then the piece waits in `pending`.
    """
    global known_objects
    try:
        current = {o.session_uid for o in bpy.data.objects}
        new = current - known_objects
        keys = {w[KEY] for w in bpy.data.workspaces if w.get(KEY)} - {WHOLE}
        if known_objects and len(new) < 200 and keys:
            pending.update((uid, set(keys)) for uid in new)
        known_objects = current
        for uid in [uid for uid, todo in pending.items() if uid not in current or not todo & keys]:
            del pending[uid]
        open_views = [w for w in bpy.context.window_manager.windows if w.workspace.get(KEY) in keys]
        tool = bonsai_tool() if pending and open_views else None
        if tool:
            storeys = Storeys(tool)
            waiting = [(o, storeys.of(o)) for o in bpy.data.objects if o.session_uid in pending]
            for window in open_views:
                area, view_key = view_area([window.screen]), window.workspace[KEY]
                if area is None or not area.spaces.active.local_view:
                    continue
                for o, key in waiting:
                    if view_key in pending[o.session_uid] and o.name in window.view_layer.objects:
                        if key is not None:       # leave alone what has no storey, such as a ceiling being drawn
                            o.local_view_set(area.spaces.active, key == view_key)
                        pending[o.session_uid].discard(view_key)
    except Exception as error:                    # a view must never get in the way of the user's work
        print("ArqBoom Floor Viewer:", error)
    return 1.0


PT_BR = {
    ("*", "Floors"): "Andares",
    ("*", "Whole project"): "Projeto inteiro",
    ("*", "Unnamed storey"): "Pavimento sem nome",
    ("*", "Open a project first: File > Open IFC Project"): "Abra antes um projeto: File > Open IFC Project",
    ("Operator", "Create Floor Views"): "Criar as vistas por andar",
    ("*", "Create one tab for the whole project and one for each storey of the open project"):
        "Cria uma aba para o projeto inteiro e uma para cada andar do projeto aberto",
    ("Operator", "Update This View"): "Atualizar esta vista",
    ("*", "Build the view of this tab again"): "Monta de novo a vista desta aba",
    ("*", "No tab with a 3D viewport was found"): "Nenhuma aba com vista 3D foi encontrada",
    ("*", "Blender allows 16 isolated views at a time: {} storeys were left out"):
        "O Blender aceita 16 vistas isoladas ao mesmo tempo: {} andares ficaram de fora",
    ("*", "Storeys with nothing to show: {}"): "Andares sem nada para mostrar: {}",
    ("*", "Floor views ready: click the tabs at the top of the window"): "Vistas prontas: clique nas abas no alto da tela",
    ("*", "Blender did not switch tabs, please try again"): "O Blender não trocou de aba, tente de novo",
    ("*", "Rooms"): "Ambientes",
    ("*", "Unnamed room"): "Ambiente sem nome",
    ("Operator", "Show Room"): "Mostrar o ambiente",
    ("*", "Show only this room, in the tab of its floor"): "Mostra só este ambiente, na aba do andar dele",
    ("Operator", "Back to Floor"): "Voltar ao andar",
    ("*", "Show the whole floor again in this tab"): "Mostra de novo o andar inteiro nesta aba",
    ("*", "Floor views ready"): "Vistas prontas",
    ("*", "Click a tab in the top row of the window, beside the Help menu:"):
        "Clique em uma aba na primeira linha da janela, ao lado do menu Ajuda:",
    ("*", "To see a single room, use the Rooms menu, beside Floors"):
        "Para ver um só ambiente, use o menu Ambientes, ao lado de Andares",
    ("*", "To see the whole floor again, click Back to Floor, beside the Rooms menu"):
        "Para ver o andar inteiro de novo, clique em Voltar ao andar, ao lado do menu Ambientes",
    ("*", "This room was not found in the open project"): "Este ambiente não foi encontrado no projeto aberto",
    ("*", "This room has no volume or no pieces to show in the project"):
        "Este ambiente não tem volume ou não tem peças para mostrar no projeto",
    ("*", "Blender allows 16 isolated views at a time: close a floor tab and try again"):
        "O Blender aceita 16 vistas isoladas ao mesmo tempo: feche uma aba de andar e tente de novo",
    ("*", "This project has no rooms (IfcSpace)"): "Este projeto não tem ambientes (IfcSpace)",
    ("*", "Create them in Bonsai, one space per room, and open this menu again"):
        "Crie-os no Bonsai, um espaço por ambiente, e abra este menu de novo",
    ("*", "Open the tab of a floor to list its rooms"): "Abra a aba de um andar para ver os ambientes dele",
    ("*", "This view has nothing to show in the open project"): "Esta vista não tem nada para mostrar no projeto aberto",
}

CLASSES = (
    ARQBOOM_OT_create_floor_views,
    ARQBOOM_OT_update_floor_view,
    ARQBOOM_OT_show_room,
    ARQBOOM_OT_show_floor,
    ARQBOOM_MT_floors,
    ARQBOOM_MT_rooms,
)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.app.translations.register(__name__, {"pt_BR": PT_BR})
    bpy.types.VIEW3D_MT_editor_menus.append(draw_menu)
    bpy.app.timers.register(add_new_objects, first_interval=2, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(add_new_objects):
        bpy.app.timers.unregister(add_new_objects)
    bpy.types.VIEW3D_MT_editor_menus.remove(draw_menu)
    bpy.app.translations.unregister(__name__)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
