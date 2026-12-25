# SPDX-FileCopyrightText: 2026 ArqBoom
# SPDX-License-Identifier: GPL-3.0-or-later
"""ArqBoom Bonsai 3D Floor Viewer: one Blender tab (workspace) per storey of the IFC project open in Bonsai,
and a menu that isolates each room in the tab of its storey, also as an isometric cutaway.

Each tab uses Blender's local view. There is a single model, so an edit made in one tab shows in all of them.
Nothing is written to the IFC file.
"""
from math import ceil, isfinite, radians

import bpy
from bpy.app.translations import pgettext_iface as iface_, pgettext_rpt as rpt_
from mathutils import Euler, Vector
from mathutils.bvhtree import BVHTree

from . import cutaway

KEY = "arqboom_floor_viewer"      # custom property of our workspaces: storey GlobalId, or WHOLE
ROOM = "arqboom_room"             # custom property: GlobalId of the room (IfcSpace) shown in the tab, if any
CORNER = "arqboom_corner"         # custom property: corner (0 to 3) the isometric view of the room is seen from, if it is on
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

ROOM_LIMIT = 10_000               # m; a room larger than this is damaged data
MAX_LISTED = 200                  # rooms of one storey in the menu

known_objects = set()
job = None                        # the Job in progress, if any
pending = {}                      # new piece: storey tabs still to be told about it


def bonsai_tool():
    """Bonsai's tool module, or None when Bonsai is missing or no project is open."""
    try:
        import bonsai.tool as tool
    except ImportError:
        return None
    return tool if tool.Ifc.get() else None


def storey_of(element):
    """The IfcBuildingStorey above the element, or None. Copes with files in which places contain each other."""
    import ifcopenshell.util.element as util

    seen = set()
    while element is not None and element.id() not in seen:
        if element.is_a("IfcBuildingStorey"):
            return element
        seen.add(element.id())
        element = util.get_parent(element)
    return None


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
        # storey of the pieces placed directly in it or in one of its rooms, to avoid asking the IFC piece by piece
        self.placed = {}
        for rel in ifc.by_type("IfcRelContainedInSpatialStructure"):
            storey = storey_of(rel.RelatingStructure)
            if storey is not None:
                self.placed.update((element.id(), storey.GlobalId) for element in rel.RelatedElements)

    def of(self, obj, only=None):
        """GlobalId of the storey that shows the object, or None when no storey view should show it.

        With `only`, the answer matters for that storey alone, and pieces of the others are dismissed early.
        """
        import ifcopenshell.util.element as util

        if obj.type != "MESH":
            return None
        element = self.tool.Ifc.get_entity(obj)
        if element is None or not element.is_a("IfcElement"):
            return None
        key = self.placed.get(element.id())
        if only and key and key != only:
            return None
        if any(element.is_a(c) for c in ("IfcFeatureElement", "IfcRoof", "IfcGeographicElement")):
            return None
        predefined = util.get_predefined_type(element)
        if (element.is_a("IfcCovering") and predefined == "CEILING") or (element.is_a("IfcSlab") and predefined == "ROOF"):
            return None
        whole = util.get_aggregate(element)
        if whole is not None and whole.is_a("IfcRoof"):
            return None
        if key is None:                           # a part of another piece, a window in its opening...
            container = storey_of(element)
            key = container.GlobalId if container is not None else None
        if key not in self.heights or (only and key != only):
            return None
        # a piece that goes on to the storey above (chimney, riser, tall column) would cover the view
        base = self.heights[key]
        above = [z for z in self.heights.values() if z >= base + MIN_STOREY_HEIGHT]
        if above and not element.is_a("IfcWall"):
            top = max((obj.matrix_world @ Vector(corner)).z for corner in obj.bound_box)
            if top > above[0] + (CROSSING if len(above) > 1 else CROSSING_TOP):
                return None
        return key


class Room:
    """The volume of an IfcSpace, to find out which pieces make up the room."""

    def __init__(self, obj):
        mesh, matrix = obj.data, obj.matrix_world
        mesh.calc_loop_triangles()
        self.points = [matrix @ v.co for v in mesh.vertices]
        triangles = [tuple(t.vertices) for t in mesh.loop_triangles]
        if not self.points or not all(isfinite(c) for p in self.points for c in p):
            raise ValueError("room without a valid volume")
        self.low = Vector([min(p[i] for p in self.points) for i in range(3)])
        self.high = Vector([max(p[i] for p in self.points) for i in range(3)])
        corners = [[self.points[i] - self.low for i in t] for t in triangles]
        volume = sum(a.dot(b.cross(c)) for a, b, c in corners) / 6
        if abs(volume) < 0.001 or max(self.high - self.low) > ROOM_LIMIT:
            raise ValueError("room without a valid volume")
        corners = [[self.points[i] for i in t] for t in triangles]
        self.tree = BVHTree.FromPolygons(self.points, triangles)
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
            # the limit keeps needle-shaped faces from asking for millions of points
            n = min(50, max(2, ceil(max((b - a).length, (c - a).length, (c - b).length) / spacing)))
            for i in range(n):
                for j in range(n - i):
                    u, v = (i + 1 / 3) / n, (j + 1 / 3) / n
                    samples.append((a + (b - a) * u + (c - a) * v, normal))
        return samples[::ceil(len(samples) / 4000)] if samples else samples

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
            reach, inverse = ROOM_FINISH if finish else ROOM_REACH, obj.matrix_world.inverted_safe()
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
    found = {}
    for space in tool.Ifc.get().by_type("IfcSpace"):
        parent = storey_of(space)
        if parent is not None:
            found.setdefault(parent.GlobalId, (parent, []))[1].append(space)
    order = Storeys(tool).heights if found else {}
    return [(found[key][0], sorted(found[key][1], key=room_label)) for key in order if key in found]


def find_room(tool, guid):
    return next((s for s in tool.Ifc.get().by_type("IfcSpace") if s.GlobalId == guid), None)


def frame(area, region, points):
    """Point the 3D viewport, in perspective or not, at the points, just far enough to fit them all."""
    space = area.spaces.active
    view = space.region_3d
    turn = view.view_rotation.to_matrix()
    centre = sum(points, Vector()) / len(points)
    slope = 36 / space.lens                       # Blender's viewport sensor is 72 mm wide on the longer side
    longer = max(region.width, region.height)
    limits = slope * region.width / longer, slope * region.height / longer
    local = [turn.transposed() @ (p - centre) for p in points]
    if view.view_perspective == "ORTHO":
        middle = [(min(p[i] for p in local) + max(p[i] for p in local)) / 2 for i in (0, 1)]
        centre += turn @ Vector((*middle, 0))
        distance = max(abs(p[i] - middle[i]) / limits[i] for p in local for i in (0, 1))
    else:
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


def forget_room(workspace):
    for name in (ROOM, CORNER):
        if name in workspace:
            del workspace[name]


def shown_pieces(tool, space, layer):
    """(object, IFC element) of what the viewport shows, without the spaces and other things that are not built."""
    pieces = [(o, tool.Ifc.get_entity(o)) for o in layer.objects if o.type == "MESH" and o.visible_in_viewport_get(space)]
    return [(o, e) for o, e in pieces if e is not None and e.is_a("IfcElement") and not e.is_a("IfcFeatureElement")]


def build_view(window, storeys):
    """Isolate the room or the storey of the window's current tab. Returns False when there is nothing to show."""
    workspace, tool = window.workspace, storeys.tool
    key, area = workspace.get(KEY), view_area([window.screen])
    if area is None or key is None:
        return False
    space = area.spaces.active
    region = next(r for r in area.regions if r.type == "WINDOW")
    layer = window.view_layer
    if bpy.context.mode == "OBJECT":
        cutaway.close(workspace, space)
    room = None
    if workspace.get(ROOM):
        entity = find_room(tool, workspace[ROOM])
        obj = tool.Ifc.get_object(entity) if entity else None
        if obj is None or obj.type != "MESH" or not obj.data.polygons:
            forget_room(workspace)
            return False
        try:
            room = Room(obj)
        except ValueError:
            forget_room(workspace)
            return False
    box = None
    selected, active = [o for o in layer.objects if o.select_get()], layer.objects.active
    with bpy.context.temp_override(window=window, area=area, region=region, space_data=space):
        if bpy.context.mode != "OBJECT":
            return False
        if space.region_quadviews:
            bpy.ops.screen.region_quadview()
        if space.local_view:
            bpy.ops.view3d.localview(frame_selected=False)
        targets = [o for o in layer.objects if o.visible_get() and (key == WHOLE or storeys.of(o, only=key) == key)]
        if room:
            targets = [o for o in targets if room.includes(o, tool.Ifc.get_entity(o))]
        if room and targets and CORNER in workspace:
            pieces = [(o, tool.Ifc.get_entity(o)) for o in targets]
            if workspace[CORNER] < 0:             # not chosen yet
                workspace[CORNER] = cutaway.best_corner(room, pieces)
            box = cutaway.Box(room, workspace[CORNER])
            box.fit(room, pieces)
            targets = [o for o, e in pieces if not cutaway.hides(room, o, e, box.viewer)]
        for o in selected:
            o.select_set(False)
        for o in targets:
            o.select_set(True)
        try:
            space.region_3d.view_perspective = "PERSP"
            angles = (62, 0, -28) if key == WHOLE else (32, 0, 0) if room else (38, 0, 0)
            space.region_3d.view_rotation = Euler([radians(a) for a in angles]).to_quaternion()
            if box:
                space.region_3d.view_perspective, space.region_3d.view_rotation = "ORTHO", box.rotation
            if targets:
                if key != WHOLE:
                    bpy.ops.view3d.localview(frame_selected=False)
                if box:
                    frame(area, region, box.corners())
                    cutaway.drawing_look(workspace, space)
                    cutaway.clip(area, box)
                    cut = cutaway.cuts[workspace.session_uid] = cutaway.Cut(box)
                    cut.update(shown_pieces(tool, space, layer))
                elif room:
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


def popup(window, title, lines, icon):
    def draw(menu, _context):
        for text, line_icon in lines:
            menu.layout.label(text=text, icon=line_icon, translate=False)

    with bpy.context.temp_override(window=window):
        bpy.context.window_manager.popup_menu(draw, title=title, icon=icon)


def warn(window, text):
    popup(window, "ArqBoom Bonsai 3D Floor Viewer", [(text, "NONE")], "ERROR")


def busy():
    return bpy.app.timers.is_registered(advance)


def find_workspace(uid):
    return next((w for w in bpy.data.workspaces if w.session_uid == uid), None)


class Job:
    """Opens the tabs of `keys` one after the other, creating the missing ones, then calls finish().

    A change of tab only takes effect on the next redraw, hence one step per timer tick. Between two ticks the user
    may close the window, delete a tab, open another project or turn the add-on off, so nothing that belongs to
    Blender is kept from one tick to the next, only its identifiers.
    """

    def __init__(self, context, storeys, keys, ready, finish):
        own = [w for w in bpy.data.workspaces if w.get(KEY)]
        others = [w for w in (bpy.data.workspaces.get("BIM"), context.workspace, *bpy.data.workspaces) if w and w not in own]
        self.base = next((w.session_uid for w in others if view_area(w.screens)), None)
        self.window, self.ifc = context.window.as_pointer(), storeys.tool.Ifc.get()
        self.storeys, self.queue, self.ready, self.finish = storeys, list(keys), ready, finish
        self.step = self.waited = 0
        self.before = set()

    def find_window(self):
        return next((w for w in bpy.context.window_manager.windows if w.as_pointer() == self.window), None)

    def advance(self):
        """One step. Returns True while there is work left."""
        window, tool = self.find_window(), bonsai_tool()
        if window is None or tool is None or tool.Ifc.get() is not self.ifc:
            return False
        with bpy.context.temp_override(window=window):
            if bpy.context.mode != "OBJECT":
                warn(window, iface_("Interrupted: go back to Object Mode and try again"))
                return False
            if not self.queue:
                self.finish(window)
                return False
            self.waited += 1
            base = find_workspace(self.base)
            if self.waited > 150 or base is None:           # about 15 s without finishing one tab
                warn(window, iface_("Blender did not switch tabs, please try again"))
                return False
            self.open_tab(window, base, self.queue[0])
        return True

    def open_tab(self, window, base, key):
        if self.step == 0:
            view = find_view(key)
            window.workspace = view or base
            self.step = 4 if view else 1
        elif self.step == 1:
            if window.workspace == base:
                self.before = {w.session_uid for w in bpy.data.workspaces}
                bpy.ops.workspace.duplicate()
                self.step = 2
            else:
                window.workspace = base
        elif self.step == 2:
            view = next((w for w in bpy.data.workspaces if w.session_uid not in self.before), None)
            if view:
                view[KEY] = key
                forget_room(view)
                view.name = iface_("Whole project") if key == WHOLE else self.storeys.names[key]
                window.workspace = view
                self.step = 3
        elif window.workspace.get(KEY) != key:              # not redrawn yet, or the user went to another tab
            view = find_view(key)
            if view is None:
                self.step = 0
            elif self.waited % 5 == 0:
                window.workspace = view
        elif self.step == 4 or not join_viewports(window):  # joins one pair per tick, only in a tab just created
            self.ready(window, key)
            self.queue.pop(0)
            self.step = self.waited = 0


def advance():
    """Timer that carries the current job on. Blender drops it by itself when another .blend is opened."""
    global job
    try:
        if job and job.advance():
            return 0.1
    except Exception as error:
        print("ArqBoom Floor Viewer:", error)
    job = None
    return None


def start(*args):
    global job
    job = Job(*args)
    if job.base is None:
        warn(bpy.context.window, iface_("No tab with a 3D viewport was found"))
        job = None
        return {"CANCELLED"}
    bpy.app.timers.register(advance, first_interval=0.05)
    return {"FINISHED"}


class ARQBOOM_OT_create_floor_views(bpy.types.Operator):
    bl_idname = "arqboom.create_floor_views"
    bl_label = "Create Floor Views"
    bl_description = "Create one tab for the whole project and one for each storey of the open project"

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and not busy() and bonsai_tool() is not None

    def execute(self, context):
        storeys, empty = Storeys(bonsai_tool()), []
        keys = list(storeys.names)
        skipped = len(keys) - free_local_views()
        if skipped > 0:
            keys = keys[:-skipped]

        def ready(window, key):
            forget_room(window.workspace)
            if not build_view(window, storeys) and key != WHOLE:
                empty.append(storeys.names[key])
            bpy.ops.workspace.reorder_to_front()

        def finish(window):
            names = [w.name for key in (WHOLE, *storeys.names) if (w := find_view(key))]
            lines = [(iface_("Click a tab in the top row of the window, beside the Help menu:"), "NONE")]
            lines += [(name, "WORKSPACE") for name in names[:8]] + ([("...", "NONE")] if len(names) > 8 else [])
            lines.append((iface_("To see a single room, use the Rooms menu, beside Floors"), "HOME"))
            if skipped > 0:
                lines.append((iface_("Blender allows 16 isolated views at a time. Storeys left out: ") + str(skipped), "ERROR"))
            if empty:
                lines.append((iface_("Storeys with nothing to show: ") + ", ".join(n[:40] for n in empty[:8]), "ERROR"))
            popup(window, iface_("Floor views ready"), lines, "CHECKMARK")

        return start(context, storeys, keys[::-1] + [WHOLE], ready, finish)    # backwards: each tab goes to the front


class ARQBOOM_OT_show_room(bpy.types.Operator):
    bl_idname = "arqboom.show_room"
    bl_label = "Show Room"
    bl_description = "Show only this room, in the tab of its floor"

    room: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    isometric: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        if properties.isometric:
            return iface_("Isometric view of this room, without the ceiling and the two walls in front")
        return iface_(cls.bl_description)

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and not busy() and bonsai_tool() is not None

    def execute(self, context):
        tool, room, isometric = bonsai_tool(), self.room, self.isometric
        entity = find_room(tool, room)
        storey = storey_of(entity) if entity else None
        if storey is None:
            self.report({"ERROR"}, rpt_("This room was not found in the open project"))
            return {"CANCELLED"}
        if find_view(storey.GlobalId) is None and not free_local_views(everything=True):
            self.report({"ERROR"}, rpt_("Blender allows 16 isolated views at a time: close a floor tab and try again"))
            return {"CANCELLED"}
        storeys = Storeys(tool)

        def ready(window, _key):
            forget_room(window.workspace)
            window.workspace[ROOM] = room
            if isometric:
                window.workspace[CORNER] = -1
            if not build_view(window, storeys):             # never leave an empty tab behind
                forget_room(window.workspace)
                build_view(window, storeys)
                warn(window, iface_("This room has no volume or no pieces to show in the project"))

        return start(context, storeys, [storey.GlobalId], ready, lambda window: None)


class ARQBOOM_OT_show_floor(bpy.types.Operator):
    bl_idname = "arqboom.show_floor"
    bl_label = "Back to Floor"
    bl_description = "Show the whole floor again in this tab"

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and not busy() and context.workspace.get(ROOM) is not None and bonsai_tool() is not None

    def execute(self, context):
        forget_room(context.workspace)
        build_view(context.window, Storeys(bonsai_tool()))
        return {"FINISHED"}


class ARQBOOM_OT_isometric(bpy.types.Operator):
    bl_idname = "arqboom.isometric"
    bl_label = "Isometric"
    bl_description = "Turn on or off the isometric view of this room, without the ceiling and the two walls in front"

    turn: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        return iface_("See the room from the next corner" if properties.turn else cls.bl_description)

    @classmethod
    def poll(cls, context):
        return ARQBOOM_OT_show_floor.poll(context)

    def execute(self, context):
        workspace = context.workspace
        if self.turn and CORNER in workspace:
            workspace[CORNER] = (workspace[CORNER] + 1) % 4
        elif CORNER in workspace:
            del workspace[CORNER]
        else:
            workspace[CORNER] = -1
        if not build_view(context.window, Storeys(bonsai_tool())):
            self.report({"WARNING"}, rpt_("This view has nothing to show in the open project"))
        return {"FINISHED"}


class ARQBOOM_OT_update_floor_view(bpy.types.Operator):
    bl_idname = "arqboom.update_floor_view"
    bl_label = "Update This View"
    bl_description = "Build the view of this tab again"

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and not busy() and context.workspace.get(KEY) is not None and bonsai_tool() is not None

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


def list_rooms(layout, context, isometric):
    tool = bonsai_tool()
    if tool is None:
        layout.label(text="Open a project first: File > Open IFC Project")
        return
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
        for room in rooms[:MAX_LISTED]:
            shown = context.workspace.get(ROOM) == room.GlobalId and (CORNER in context.workspace) == isometric
            icon = "RADIOBUT_ON" if shown else "RADIOBUT_OFF"
            button = layout.operator("arqboom.show_room", text=room_label(room), icon=icon, translate=False)
            button.room, button.isometric = room.GlobalId, isometric
        if len(rooms) > MAX_LISTED:
            layout.label(text="...", translate=False)


class ARQBOOM_MT_isometric(bpy.types.Menu):
    bl_idname = "ARQBOOM_MT_isometric"
    bl_label = "Isometric View"

    def draw(self, context):
        list_rooms(self.layout, context, True)


class ARQBOOM_MT_rooms(bpy.types.Menu):
    bl_idname = "ARQBOOM_MT_rooms"
    bl_label = "Rooms"

    def draw(self, context):
        if bonsai_tool():
            if context.workspace.get(ROOM):
                self.layout.operator("arqboom.show_floor", icon="LOOP_BACK")
            self.layout.menu("ARQBOOM_MT_isometric", icon="CUBE")
            self.layout.separator()
        list_rooms(self.layout, context, False)


def draw_menu(self, context):
    self.layout.menu("ARQBOOM_MT_floors")
    self.layout.menu("ARQBOOM_MT_rooms")
    if context.workspace.get(ROOM):
        self.layout.operator("arqboom.show_floor", icon="LOOP_BACK")
        isometric = CORNER in context.workspace
        self.layout.operator("arqboom.isometric", icon="CUBE", depress=isometric)
        if isometric:
            self.layout.operator("arqboom.isometric", text="Turn", icon="FILE_REFRESH").turn = True


def refresh_cuts():
    """Fill the cuts of the isometric views on screen again when a piece in them changed."""
    for uid in set(cutaway.cuts) - {w.session_uid for w in bpy.data.workspaces}:
        del cutaway.cuts[uid]
    tool = bonsai_tool() if cutaway.cuts and bpy.context.mode == "OBJECT" else None
    for window in bpy.context.window_manager.windows if tool else ():
        cut, area = cutaway.cuts.get(window.workspace.session_uid), view_area([window.screen])
        if cut and area and area.spaces.active.local_view and cut.update(shown_pieces(tool, area.spaces.active, window.view_layer)):
            area.tag_redraw()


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
        if not busy():
            refresh_cuts()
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
    ("*", "Blender allows 16 isolated views at a time. Storeys left out: "):
        "O Blender aceita 16 vistas isoladas ao mesmo tempo. Andares que ficaram de fora: ",
    ("*", "Storeys with nothing to show: "): "Andares sem nada para mostrar: ",
    ("*", "Interrupted: go back to Object Mode and try again"): "Interrompido: volte ao modo de objeto e tente de novo",
    ("*", "Blender did not switch tabs, please try again"): "O Blender não trocou de aba, tente de novo",
    ("*", "Rooms"): "Ambientes",
    ("*", "Unnamed room"): "Ambiente sem nome",
    ("Operator", "Show Room"): "Mostrar o ambiente",
    ("*", "Show only this room, in the tab of its floor"): "Mostra só este ambiente, na aba do andar dele",
    ("Operator", "Back to Floor"): "Voltar ao andar",
    ("Operator", "Isometric"): "Isométrica",
    ("*", "Isometric View"): "Vista isométrica",
    ("Operator", "Turn"): "Girar",
    ("*", "Turn on or off the isometric view of this room, without the ceiling and the two walls in front"):
        "Liga ou desliga a vista isométrica deste ambiente, sem o forro e sem as duas paredes da frente",
    ("*", "Isometric view of this room, without the ceiling and the two walls in front"):
        "Vista isométrica deste ambiente, sem o forro e sem as duas paredes da frente",
    ("*", "See the room from the next corner"): "Mostra o ambiente a partir do próximo canto",
    ("*", "Show the whole floor again in this tab"): "Mostra de novo o andar inteiro nesta aba",
    ("*", "Floor views ready"): "Vistas prontas",
    ("*", "Click a tab in the top row of the window, beside the Help menu:"):
        "Clique em uma aba na primeira linha da janela, ao lado do menu Ajuda:",
    ("*", "To see a single room, use the Rooms menu, beside Floors"):
        "Para ver um só ambiente, use o menu Ambientes, ao lado de Andares",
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
    ARQBOOM_OT_isometric,
    ARQBOOM_MT_floors,
    ARQBOOM_MT_isometric,
    ARQBOOM_MT_rooms,
)


draw_handler = None


def register():
    global draw_handler
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.app.translations.register(__name__, {"pt_BR": PT_BR})
    bpy.types.VIEW3D_MT_editor_menus.append(draw_menu)
    draw_handler = bpy.types.SpaceView3D.draw_handler_add(cutaway.draw_cuts, (), "WINDOW", "POST_VIEW")
    bpy.app.timers.register(add_new_objects, first_interval=2, persistent=True)


def unregister():
    global job, draw_handler
    if draw_handler:
        bpy.types.SpaceView3D.draw_handler_remove(draw_handler, "WINDOW")
        draw_handler = None
    cutaway.cuts.clear()
    if busy():
        bpy.app.timers.unregister(advance)
    job = None
    pending.clear()
    known_objects.clear()
    if bpy.app.timers.is_registered(add_new_objects):
        bpy.app.timers.unregister(add_new_objects)
    bpy.types.VIEW3D_MT_editor_menus.remove(draw_menu)
    bpy.app.translations.unregister(__name__)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
