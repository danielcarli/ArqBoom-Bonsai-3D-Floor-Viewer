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

from . import cutaway, visibility

KEY = "arqboom_floor_viewer"      # custom property of our workspaces: storey GlobalId, or WHOLE
ROOM = "arqboom_room"             # custom property: GlobalId of the room (IfcSpace) shown in the tab, if any
CORNER = "arqboom_corner"         # custom property: corner (0 to 3) the isometric view of the room is seen from, if it is on
WHOLE = "WHOLE"
MAX_LOCAL_VIEWS = 16              # Blender's limit of local views open at the same time
MIN_STOREY_HEIGHT = 1.5           # m; closer levels (split level, slab level) are not "the storey above"
CROSSING = 0.5                    # m of a piece of another storey inside this one for it to show here too (chimney, riser)
BELOW = 0.6                       # m shown below the level of a floor, for its slab and what hangs from it
ROOM_REACH = 0.3                  # m from the face of the room to the wall or floor that encloses it
ROOM_FINISH = 0.08                # m, same, for wall and floor finishes, so that the next room's are left out
MAX_ROOMS_LISTED = 60             # above this, the menu lists only the rooms of the open tab's storey
STAIRS = ("IfcStair", "IfcStairFlight", "IfcRamp", "IfcRampFlight", "IfcRailing")
# pieces that belong to a room just by touching it; the volume of a room often stops at the stairs
ENCLOSING = ("IfcWall", "IfcSlab", "IfcWindow", "IfcDoor", "IfcCurtainWall", "IfcPlate", "IfcMember", "IfcColumn", "IfcBeam", *STAIRS)

ROOM_LIMIT = 10_000               # m; a room larger than this is damaged data
MAX_LISTED = 200                  # rooms of one storey in the menu
MAX_HIDDEN_LISTED = 20            # hidden pieces listed one by one in the panel

known_objects = set()
job = None                        # the Job in progress, if any
present = {}                      # session_uid of the tab: {kind: how many pieces of it the view has}
trouble = None                    # why build_view had nothing to show the last time, if there is more to say than that
pending = {}                      # new piece: storey tabs still to be told about it


def bonsai_tool():
    """Bonsai's tool module, or None when Bonsai is missing or no project is open."""
    try:
        import bonsai.tool as tool
    except ImportError:
        return None
    return tool if tool.Ifc.get() else None


def placement(obj):
    """World matrix of an object, also when it is hidden.

    Bonsai hides the rooms, and after an undo Blender leaves `matrix_world` of hidden objects at the origin until they
    are shown again. The position itself is kept, so the matrix is worked out from it.
    """
    if obj.parent is None or obj.parent_type != "OBJECT":
        return obj.matrix_basis.copy()
    return placement(obj.parent) @ obj.matrix_parent_inverse @ obj.matrix_basis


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
            z = placement(obj).translation.z if obj else (storey.Elevation or 0) * scale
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

        self.found = {}

    def above(self, key):
        """Height of the storey above, or None for the last one."""
        return min((z for z in self.heights.values() if z >= self.heights[key] + MIN_STOREY_HEIGHT), default=None)

    def of(self, obj):
        """GlobalIds of the storeys that show the object: its own and the ones it goes through. None when no storey view should."""
        if obj.session_uid not in self.found:
            self.found[obj.session_uid] = self.find(obj)
        return self.found[obj.session_uid]

    def find(self, obj):
        import ifcopenshell.util.element as util

        if obj.type != "MESH":
            return None
        element = self.tool.Ifc.get_entity(obj)
        if element is None or not element.is_a("IfcElement"):
            return None
        if any(element.is_a(c) for c in ("IfcFeatureElement", "IfcRoof", "IfcGeographicElement")):
            return None
        if element.is_a("IfcSlab") and util.get_predefined_type(element) == "ROOF":
            return None
        whole = util.get_aggregate(element)
        if whole is not None and whole.is_a("IfcRoof"):
            return None
        own = self.placed.get(element.id())
        if own is None:                           # a part of another piece, a window in its opening...
            container = storey_of(element)
            own = container.GlobalId if container is not None else None
        if own not in self.heights:
            return None
        matrix = placement(obj)
        heights = [(matrix @ Vector(corner)).z for corner in obj.bound_box]
        low, high, keys = min(heights), max(heights), {own}
        for key, z in self.heights.items():
            # levels too close to its own (split level, slab level) are not another storey
            if abs(z - self.heights[own]) >= MIN_STOREY_HEIGHT and high > z + CROSSING:
                top = self.above(key)
                if (high if top is None else min(high, top)) - max(low, z) >= CROSSING:
                    keys.add(key)
        return keys


class Room:
    """The volume of an IfcSpace, to find out which pieces make up the room."""

    def __init__(self, obj):
        mesh, matrix = obj.data, placement(obj)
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

    def slices(self, obj):
        """Points where the edges of a piece cross five heights of the room."""
        mesh, points = obj.data, []
        places = [obj.matrix_world @ v.co for v in mesh.vertices]
        levels = [self.low.z + (self.high.z - self.low.z) * k / 6 for k in range(1, 6)]
        for edge in mesh.edges[::ceil(len(mesh.edges) / 20_000) or 1]:
            a, b = (places[i] for i in edge.vertices)
            points += [a + (b - a) * ((z - a.z) / (b.z - a.z)) for z in levels if (a.z > z) != (b.z > z)]
        return points[::max(1, len(points) // 150)]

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
        if not any(element.is_a(c) for c in STAIRS) and (max(p.z for p in box) > self.high.z + ROOM_REACH or min(p.z for p in box) < self.low.z - ROOM_REACH):
            # what goes through the room, such as a chimney, may have all its vertices in other storeys
            chosen = self.slices(obj)
            return bool(chosen) and sum(self.contains(p) for p in chosen) >= 0.25 * len(chosen)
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


def view_name(workspace):
    """The view that the choice of hidden pieces belongs to: the floor or one of its rooms."""
    return workspace.get(ROOM) or "floor"


class Content:
    """What the current tab has to show: its room, if any, the box that cuts it, all its pieces and the visible ones."""

    def __init__(self, window, storeys):
        workspace, layer = window.workspace, window.view_layer
        tool, key = storeys.tool, workspace[KEY]
        self.room = self.box = None
        self.shapeless = False                    # the room has no valid volume
        self.pieces = self.targets = []           # of (object, IFC element)
        if workspace.get(ROOM):
            entity = find_room(tool, workspace[ROOM])
            obj = tool.Ifc.get_object(entity) if entity else None
            try:
                if obj is None or obj.type != "MESH" or not obj.data.polygons:
                    raise ValueError("room without a shape")
                self.room = Room(obj)
            except ValueError:
                forget_room(workspace)
                self.shapeless = True
                return
        choice = visibility.Choice(workspace, view_name(workspace))
        isometric = self.room is not None and CORNER in workspace
        with bpy.context.temp_override(window=window, area=None, region=None):       # or only what the viewport already shows would count
            pieces = [(o, tool.Ifc.get_entity(o)) for o in layer.objects if key in (storeys.of(o) or ()) and o.visible_get()]
        if self.room:
            pieces = [(o, e) for o, e in pieces if self.room.includes(o, e)]
        ceilings = [(o, e) for o, e in pieces if visibility.is_ceiling(e)]
        covers = {o for o, _ in ceilings}
        built = [(o, e) for o, e in pieces if o not in covers]
        if not built:
            return
        left_out = set()
        if isometric:
            if workspace[CORNER] < 0:             # not chosen yet
                workspace[CORNER] = cutaway.best_corner(self.room, built)
            self.box = cutaway.Box(self.room, workspace[CORNER])
            self.box.fit(self.room, built)
            left_out = {o for o, e in built if cutaway.hides(self.room, o, e, self.box.viewer)}
            # a whole ceiling would cover the room, but the coves along the far walls are part of the drawing
            coves = [(o, e) for o, e in ceilings if cutaway.is_cove(self.room, o)]
            front, places = cutaway.coves_in_front(self.room, coves, self.box)
            left_out.update(front, covers - {o for o, _ in coves})
            left_out.update(o for o, e in built if e.is_a("IfcLightFixture") and cutaway.within(o, places))
        else:
            if not choice.ceilings:
                left_out = covers
            level = storeys.heights[key]
            lowest = not any(z <= level - MIN_STOREY_HEIGHT for z in storeys.heights.values())
            self.box = cutaway.Level(built, None if lowest else level - BELOW, storeys.above(key))
        self.pieces = pieces
        self.targets = [(o, e) for o, e in pieces if o not in left_out and not choice.hides(e)]
        counts = {}
        for o, e in pieces:
            if o not in left_out or o in covers and not isometric:
                kind = visibility.kind_of(e)
                counts[kind] = counts.get(kind, 0) + 1
        present[workspace.session_uid] = counts


def cut_view(window, area, storeys, content):
    """Cut the viewport by the box and fill the cuts. A floor that nothing goes through is left as it is."""
    workspace, space = window.workspace, area.spaces.active
    if content.box is None or isinstance(content.box, cutaway.Level) and not content.box.cuts():
        cutaway.cuts.pop(workspace.session_uid, None)
        space.region_3d.use_clip_planes = False
        return
    cutaway.clip(area, content.box)
    cut = cutaway.cuts[workspace.session_uid] = cutaway.Cut(content.box)
    cut.update(shown_pieces(storeys.tool, space, window.view_layer))


def build_view(window, storeys):
    """Isolate the room or the storey of the window's current tab. Returns False when there is nothing to show."""
    global trouble
    trouble = None
    workspace = window.workspace
    key, area = workspace.get(KEY), view_area([window.screen])
    if area is None or key is None:
        return False
    space = area.spaces.active
    region = next(r for r in area.regions if r.type == "WINDOW")
    layer = window.view_layer
    selected, active = [o for o in layer.objects if o.select_get()], layer.objects.active
    with bpy.context.temp_override(window=window, area=area, region=region, space_data=space):
        if bpy.context.mode != "OBJECT":
            return False
        cutaway.close(workspace, space)
        if space.region_quadviews:
            bpy.ops.screen.region_quadview()
        if space.local_view:
            bpy.ops.view3d.localview(frame_selected=False)
        content = None
        if key == WHOLE:
            targets = [o for o in layer.objects if o.visible_get()]
        else:
            content = Content(window, storeys) if key in storeys.heights else None
            if content is None or not content.pieces:
                if content and content.shapeless:
                    trouble = iface_("This room has no volume in the project")
                elif workspace.get(ROOM):
                    trouble = iface_("No visible piece was found in this room")
                return False
            if not content.targets:               # the user hid everything: start over instead of an empty view
                choice = visibility.Choice(workspace, view_name(workspace))
                choice.pieces, choice.kinds = set(), set()
                choice.save()
                content = Content(window, storeys)
            targets = [o for o, _ in content.targets]
        room = content.room if content else None
        isometric = room is not None and CORNER in workspace
        for o in selected:
            o.select_set(False)
        for o in targets:
            o.select_set(True)
        try:
            space.region_3d.view_perspective = "PERSP"
            angles = (62, 0, -28) if key == WHOLE else (32, 0, 0) if room else (38, 0, 0)
            space.region_3d.view_rotation = Euler([radians(a) for a in angles]).to_quaternion()
            if targets and key == WHOLE:
                bpy.ops.view3d.view_selected(use_all_regions=False)
            elif targets:
                bpy.ops.view3d.localview(frame_selected=False)
                if isometric:
                    space.region_3d.view_perspective, space.region_3d.view_rotation = "ORTHO", content.box.rotation
                    cutaway.drawing_look(workspace, space)
                frame(area, region, content.box.corners() if isometric else room.points if room else content.box.shown())
                cut_view(window, area, storeys, content)
        except RuntimeError as error:             # e.g. too many local views open
            print("ArqBoom Floor Viewer:", error)
            trouble = iface_("Blender could not isolate the view: ") + str(error)[:120]
            return False
        finally:
            for o in targets:
                o.select_set(False)
            for o in selected:
                o.select_set(True)
            layer.objects.active = active
    return bool(targets)


def refresh_view(window, storeys):
    """Bring the pieces of the current tab up to date with the user's choice, without moving the point of view."""
    workspace, area = window.workspace, view_area([window.screen])
    if area is None or not area.spaces.active.local_view:
        return build_view(window, storeys)
    space, layer = area.spaces.active, window.view_layer
    region = next(r for r in area.regions if r.type == "WINDOW")
    content = Content(window, storeys)
    if not content.pieces:
        return build_view(window, storeys)
    targets = {o for o, _ in content.targets}
    with bpy.context.temp_override(window=window, area=area, region=region, space_data=space):
        for o in layer.objects:
            if o.local_view_get(space) != (o in targets):
                o.local_view_set(space, o in targets)
                if o not in targets and o.select_get():        # nothing out of sight stays selected
                    o.select_set(False)
        cut_view(window, area, storeys, content)
    area.tag_redraw()
    return True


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
                reason = trouble or iface_("This view has nothing to show in the open project")
                forget_room(window.workspace)
                build_view(window, storeys)
                warn(window, reason)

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


class ViewOperator:
    """Commands that change what the current floor or room view shows."""

    @classmethod
    def poll(cls, context):
        key = context.workspace.get(KEY)
        return context.mode == "OBJECT" and not busy() and key is not None and key != WHOLE and bonsai_tool() is not None

    def choice(self, context):
        return visibility.Choice(context.workspace, view_name(context.workspace))

    def apply(self, context, choice):
        choice.save()
        refresh_view(context.window, Storeys(bonsai_tool()))
        return {"FINISHED"}


class ARQBOOM_OT_hide_selected(ViewOperator, bpy.types.Operator):
    bl_idname = "arqboom.hide_selected"
    bl_label = "Hide Selected Pieces"
    bl_description = "Hide the selected pieces in this view only. The project does not change"

    kind: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        return iface_("Hide every piece of the category of the selected ones, in this view only" if properties.kind else cls.bl_description)

    @classmethod
    def poll(cls, context):
        return ViewOperator.poll(context) and bool(context.selected_objects)

    def execute(self, context):
        tool, choice = bonsai_tool(), self.choice(context)
        elements = [e for e in map(tool.Ifc.get_entity, context.selected_objects) if e is not None and e.is_a("IfcElement")]
        if not elements:
            self.report({"WARNING"}, rpt_("Select a piece of the project first"))
            return {"CANCELLED"}
        if self.kind:
            kinds = {visibility.kind_of(e) for e in elements}
            if visibility.CEILINGS in kinds:
                choice.ceilings = False
            choice.kinds |= kinds - ({visibility.CEILINGS} if CORNER not in context.workspace else set())
        else:
            choice.pieces |= {e.GlobalId for e in elements}
        return self.apply(context, choice)


class ARQBOOM_OT_toggle_kind(ViewOperator, bpy.types.Operator):
    bl_idname = "arqboom.toggle_kind"
    bl_label = "Show or Hide Category"
    bl_description = "Show or hide this category in this view only. The project does not change"

    kind: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        choice = self.choice(context)
        if self.kind == visibility.CEILINGS and CORNER not in context.workspace:
            choice.ceilings = not choice.ceilings
            choice.kinds.discard(self.kind)
        else:
            choice.kinds ^= {self.kind}
        return self.apply(context, choice)


class ARQBOOM_OT_show_hidden(ViewOperator, bpy.types.Operator):
    bl_idname = "arqboom.show_hidden"
    bl_label = "Show Everything Again"
    bl_description = "Show again everything that was hidden in this view"

    piece: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        return iface_("Show this piece again" if properties.piece else cls.bl_description)

    def execute(self, context):
        choice = self.choice(context)
        if self.piece:
            choice.pieces.discard(self.piece)
        else:
            choice.pieces, choice.kinds = set(), set()
        return self.apply(context, choice)


class ARQBOOM_PT_visibility(bpy.types.Panel):
    bl_idname = "ARQBOOM_PT_visibility"
    bl_label = "Visibility in this View"
    bl_space_type = "VIEW_3D"
    bl_region_type = "HEADER"
    bl_ui_units_x = 13

    def draw(self, context):
        layout, tool, workspace = self.layout, bonsai_tool(), context.workspace
        layout.label(text="Visibility in this View")
        if tool is None or not workspace.get(KEY) or workspace[KEY] == WHOLE:
            layout.label(text="Open the tab of a floor first", icon="INFO")
            return
        choice, counts = visibility.Choice(workspace, view_name(workspace)), present.get(workspace.session_uid, {})
        column = layout.column(align=True)
        for kind, name, _ in visibility.KINDS:
            if kind in counts or kind in choice.kinds:
                shown = choice.ceilings if kind == visibility.CEILINGS and CORNER not in workspace else kind not in choice.kinds
                text = f"{iface_(name)} ({counts.get(kind, 0)})"
                icon = "CHECKBOX_HLT" if shown else "CHECKBOX_DEHLT"
                row = column.row()
                row.alignment = "LEFT"
                row.operator("arqboom.toggle_kind", text=text, icon=icon, emboss=False, translate=False).kind = kind
        layout.separator()
        layout.operator("arqboom.hide_selected", icon="HIDE_ON")
        if choice.pieces:
            layout.label(text="Hidden pieces, click to show again:")
            column = layout.column(align=True)
            for guid in sorted(choice.pieces)[:MAX_HIDDEN_LISTED]:
                element = find_piece(tool, guid)
                if element is not None:
                    name = (element.Name or element.is_a())[:60]
                    row = column.row()
                    row.alignment = "LEFT"
                    row.operator("arqboom.show_hidden", text=name, icon="HIDE_OFF", emboss=False, translate=False).piece = guid
            if len(choice.pieces) > MAX_HIDDEN_LISTED:
                column.label(text="...", translate=False)
        if choice.pieces or choice.kinds:
            layout.operator("arqboom.show_hidden", icon="LOOP_BACK")


def find_piece(tool, guid):
    try:
        return tool.Ifc.get().by_guid(guid)
    except RuntimeError:                          # deleted, or from another project
        return None


def draw_context_menu(self, context):
    if ViewOperator.poll(context) and context.selected_objects:
        self.layout.separator()
        self.layout.operator("arqboom.hide_selected", text="Hide in this View: Selected Pieces", icon="HIDE_ON")
        self.layout.operator("arqboom.hide_selected", text="Hide in this View: Whole Category", icon="HIDE_ON").kind = True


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
    if context.workspace.get(KEY) and context.workspace[KEY] != WHOLE:
        self.layout.popover("ARQBOOM_PT_visibility", text="Visibility", icon="HIDE_OFF")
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
                for o, keys_shown in waiting:
                    if view_key in pending[o.session_uid] and o.name in window.view_layer.objects:
                        if keys_shown is not None:              # leave alone what has no storey
                            o.local_view_set(area.spaces.active, view_key in keys_shown)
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
    ("*", "Visibility"): "Visibilidade",
    ("*", "Visibility in this View"): "Visibilidade nesta vista",
    ("*", "Open the tab of a floor first"): "Abra antes a aba de um andar",
    ("Operator", "Hide Selected Pieces"): "Ocultar as peças selecionadas",
    ("*", "Hide the selected pieces in this view only. The project does not change"):
        "Oculta as peças selecionadas só nesta vista. O projeto não muda",
    ("*", "Hide every piece of the category of the selected ones, in this view only"):
        "Oculta todas as peças da mesma categoria das selecionadas, só nesta vista",
    ("Operator", "Hide in this View: Selected Pieces"): "Ocultar nesta vista: peças selecionadas",
    ("Operator", "Hide in this View: Whole Category"): "Ocultar nesta vista: a categoria inteira",
    ("*", "Select a piece of the project first"): "Selecione antes uma peça do projeto",
    ("Operator", "Show or Hide Category"): "Mostrar ou ocultar a categoria",
    ("*", "Show or hide this category in this view only. The project does not change"):
        "Mostra ou oculta esta categoria só nesta vista. O projeto não muda",
    ("Operator", "Show Everything Again"): "Mostrar tudo de novo",
    ("*", "Show again everything that was hidden in this view"): "Mostra de novo tudo o que foi ocultado nesta vista",
    ("*", "Show this piece again"): "Mostra esta peça de novo",
    ("*", "Hidden pieces, click to show again:"): "Peças ocultas, clique para mostrar de novo:",
    ("*", "Walls"): "Paredes",
    ("*", "Doors"): "Portas",
    ("*", "Windows"): "Janelas",
    ("*", "Slabs"): "Lajes",
    ("*", "Ceilings and coves"): "Forros e sancas",
    ("*", "Finishes"): "Revestimentos",
    ("*", "Columns and beams"): "Pilares e vigas",
    ("*", "Stairs and railings"): "Escadas e guarda-corpos",
    ("*", "Furniture"): "Mobiliário",
    ("*", "Plumbing fixtures"): "Louças, metais e reservatórios",
    ("*", "Pipes"): "Tubulações",
    ("*", "Ducts and chimneys"): "Dutos e chaminés",
    ("*", "Lighting"): "Iluminação",
    ("*", "Electrical"): "Elétrica",
    ("*", "Appliances"): "Equipamentos",
    ("*", "Other pieces"): "Outras peças",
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
    ("*", "This room has no volume in the project"): "Este ambiente não tem volume no projeto",
    ("*", "No visible piece was found in this room"): "Nenhuma peça visível foi encontrada neste ambiente",
    ("*", "Blender could not isolate the view: "): "O Blender não conseguiu isolar a vista: ",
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
    ARQBOOM_OT_hide_selected,
    ARQBOOM_OT_toggle_kind,
    ARQBOOM_OT_show_hidden,
    ARQBOOM_PT_visibility,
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
    bpy.types.VIEW3D_MT_object_context_menu.append(draw_context_menu)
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
    bpy.types.VIEW3D_MT_object_context_menu.remove(draw_context_menu)
    present.clear()
    bpy.app.translations.unregister(__name__)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
