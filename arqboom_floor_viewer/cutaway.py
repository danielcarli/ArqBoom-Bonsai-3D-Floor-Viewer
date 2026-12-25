# SPDX-FileCopyrightText: 2026 ArqBoom
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cuts of the views by a box: the isometric cutaway of a room, without the two walls nearest to the viewer and the
ceiling, and the views of a floor, where what goes on to other storeys is cut at the height of the floor.

The cut is Blender's own viewport clipping, so the pieces shown are the real ones and nothing is added to the scene.
Clipped pieces look hollow; the filled cuts are calculated here and only painted on the screen.
"""
from math import atan2, cos, isfinite, pi, radians, sin

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Euler, Vector

LOOK = "arqboom_look"             # custom property of the tab: display settings to give back to the user
TILT = radians(54.7356)           # of a true isometric view
WALL_REACH = 0.6                  # m from the face of the room to the far side of its walls
FRONT_INSET = 0.005               # m the front cuts go into the room, to leave no trace of the walls
TOP_INSET = 0.01                  # m the top cut goes below the ceiling, so that it cuts the walls
FLOOR = 0.15                      # m shown below the room when it has no slab
COVE_WIDTH = 0.8                  # m; a wider piece of ceiling would cover the room
MAX_TRIANGLES = 300_000           # a piece heavier than this is cut without being filled
SOLID = ("IfcWall", "IfcSlab", "IfcColumn", "IfcBeam", "IfcFooting")
OPAQUE = ("IfcWall", "IfcWindow", "IfcDoor", "IfcCurtainWall", "IfcPlate", "IfcMember", "IfcColumn", "IfcCovering")
SOLID_COLOUR = (0.25, 0.25, 0.25, 1)
LINE_COLOUR = (0.0, 0.0, 0.0, 1)

cuts = {}                         # session_uid of the tab: Cut


class Box:
    """The cutting box of a room, turned with its walls, seen from one of its four upper corners."""

    def __init__(self, room, corner):
        walls = [n for _, n in room.samples if abs(n.z) < 0.1]
        # walls at right angles count as the same direction
        turn = atan2(sum(sin(4 * atan2(n.y, n.x)) for n in walls), sum(cos(4 * atan2(n.y, n.x)) for n in walls)) / 4 if walls else 0
        self.axes = Vector((cos(turn), sin(turn), 0)), Vector((-sin(turn), cos(turn), 0)), Vector((0, 0, 1))
        self.low = [min(p.dot(a) for p in room.points) for a in self.axes]
        self.high = [max(p.dot(a) for p in room.points) for a in self.axes]
        self.signs = ((1, -1), (1, 1), (-1, 1), (-1, -1))[corner % 4]
        self.viewer = (self.axes[0] * self.signs[0] + self.axes[1] * self.signs[1]).normalized()
        self.rotation = Euler((TILT, 0, atan2(self.viewer.x, -self.viewer.y))).to_quaternion()

    def fit(self, room, pieces):
        """Cut at the inner face of the front walls and take in the whole thickness of the back ones and of the slab."""
        solid = [(o, o.matrix_world.inverted_safe()) for o, e in pieces if any(e.is_a(c) for c in SOLID)]
        for i in (0, 1):
            if self.signs[i] > 0:
                self.high[i] -= FRONT_INSET
                self.low[i] -= self.thickness(room, solid, -self.axes[i], -self.low[i])
            else:
                self.low[i] += FRONT_INSET
                self.high[i] += self.thickness(room, solid, self.axes[i], self.high[i])
        self.high[2] -= TOP_INSET
        self.low[2] -= self.thickness(room, solid, -self.axes[2], -self.low[2]) or FLOOR

    @staticmethod
    def thickness(room, solid, outward, limit):
        """How far the walls (or the slab) on one side of the room go, leaving out the odd thicker stretch."""
        points = [p for p, n in room.samples if n.dot(outward) > 0.95 and p.dot(outward) > limit - 0.1]
        found = []
        for point in points[::max(1, len(points) // 150)]:
            far, deepest = point + outward * WALL_REACH, 0
            for obj, inverse in solid:
                hit, place, _, _ = obj.ray_cast(inverse @ far, inverse.to_3x3() @ -outward, distance=WALL_REACH)
                if hit:
                    deepest = max(deepest, (obj.matrix_world @ place - point).dot(outward))
            if deepest > 0.01:
                found.append(deepest)
        return sorted(found)[len(found) * 3 // 4] + 0.002 if found else 0.0

    def planes(self):
        """(outward direction, position along it, axis) of the six sides."""
        for i, axis in enumerate(self.axes):
            yield axis, self.high[i], i
            yield -axis, -self.low[i], i

    def corners(self):
        x, y, z = self.axes
        return [x * a + y * b + z * c for a in (self.low[0], self.high[0]) for b in (self.low[1], self.high[1]) for c in (self.low[2], self.high[2])]


class Level:
    """The box of a floor: as wide as its pieces, cut only above and below, where they run on into other storeys."""

    def __init__(self, pieces, bottom, top):
        corners = [obj.matrix_world @ Vector(corner) for obj, _ in pieces for corner in obj.bound_box]
        corners = [p for p in corners if all(isfinite(c) for c in p)] or [Vector()]
        self.axes = Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))
        self.extent = [min(p[i] for p in corners) for i in range(3)], [max(p[i] for p in corners) for i in range(3)]
        self.low, self.high = [c - 1 for c in self.extent[0]], [c + 1 for c in self.extent[1]]
        if bottom is not None:
            self.low[2] = max(bottom, self.low[2])
        if top is not None:
            self.high[2] = min(top, self.high[2])

    planes, corners = Box.planes, Box.corners

    def cuts(self):
        return self.extent[1][2] > self.high[2] + 0.001 or self.extent[0][2] < self.low[2] - 0.001

    def shown(self):
        """Corners of what is left in view."""
        (x0, y0, z0), (x1, y1, z1) = self.extent
        return [Vector((x, y, z)) for x in (x0, x1) for y in (y0, y1) for z in (max(z0, self.low[2]), min(z1, self.high[2]))]


def is_cove(room, obj):
    """Whether a piece of ceiling is a strip along the walls, which can stay in the cutaway without covering the room."""
    size = [max(p[i] for p in obj.bound_box) - min(p[i] for p in obj.bound_box) for i in range(3)]
    scale = obj.matrix_world.to_scale()
    return min(size[0] * scale.x, size[1] * scale.y) <= COVE_WIDTH


def coves_in_front(room, pieces, box):
    """Coves on the walls that were cut off, and the lights inside them."""
    middle = [(low + high) / 2 for low, high in zip(box.low, box.high)]
    hidden, places = [], []
    for obj, _ in pieces:
        corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
        front = False
        for i in (0, 1):                          # a cove may run on into the next room: only the stretch in this one counts
            low = max(box.low[i], min(p.dot(box.axes[i]) for p in corners))
            high = min(box.high[i], max(p.dot(box.axes[i]) for p in corners))
            front |= ((low + high) / 2 - middle[i]) * box.signs[i] > (box.high[i] - box.low[i]) / 4
        if front:
            hidden.append(obj)
            places.append(([min(p[i] for p in corners) - 0.1 for i in range(3)], [max(p[i] for p in corners) + 0.1 for i in range(3)]))
    return hidden, places


def within(obj, places):
    corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
    return any(all(low[i] <= p[i] <= high[i] for p in corners for i in range(3)) for low, high in places)


def hides(room, obj, element, viewer):
    """Whether the piece is a wall, or something in a wall, that stands between the viewer and the room."""
    if not any(element.is_a(c) for c in OPAQUE):
        return False
    inverse = obj.matrix_world.inverted_safe()
    turn, front, others = inverse.to_3x3(), 0, 0
    for point, normal in room.samples[::max(1, len(room.samples) // 1200)]:
        if abs(normal.z) < 0.5 and obj.ray_cast(inverse @ (point - normal * 0.05), turn @ normal, distance=0.35)[0]:
            if normal.dot(viewer) > 0.1:
                front += 1
            else:
                others += 1
    return front > 2 * others                     # a niche or a recess has sides turned to other directions


def best_corner(room, pieces):
    """The corner on the side of the door, from which the furniture and fittings stand against the far walls."""
    boxes, doors = [], []
    for obj, element in pieces:
        if element.is_a("IfcDoor"):
            doors.append(sum((obj.matrix_world @ Vector(corner) for corner in obj.bound_box), Vector()) / 8)
        if not any(element.is_a(c) for c in (*OPAQUE, *SOLID, "IfcStair", "IfcStairFlight", "IfcRamp")):
            box = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
            # only the stretch inside the room counts
            low = Vector([max(room.low[i], min(p[i] for p in box)) for i in range(3)])
            high = Vector([min(room.high[i], max(p[i] for p in box)) for i in range(3)])
            size = high - low
            if min(size) > 0:
                boxes.append(((low + high) / 2, size.z * max(size.x, size.y)))
    scores = []
    for corner in range(4):
        box = Box(room, corner)
        centre = sum(((a * (low + high) / 2) for a, low, high in zip(box.axes, box.low, box.high)), Vector())
        # both in metres: how far from the viewer the furniture is, tall pieces counting more, and how near the door is
        furniture = sum((centre - place).dot(box.viewer) * weight for place, weight in boxes) / (sum(w for _, w in boxes) or 1)
        door = sum((place - centre).dot(box.viewer) for place in doors) / (len(doors) or 1)
        scores.append(furniture + door)
    return max(range(4), key=lambda c: round(scores[c], 3))


def section(points, triangles, normal, position):
    """Outline of the cut of a mesh by a plane, as a list of segments for each separate solid of the mesh."""
    same, ids = {}, []
    for p in points:
        ids.append(same.setdefault((round(p.x, 5), round(p.y, 5), round(p.z, 5)), len(same)))
    side = {}
    for i, p in zip(ids, points):                 # nothing lies exactly on the plane, so every outline closes
        d = p.dot(normal) - position
        side[i] = (d if abs(d) > 1e-6 else 1e-6, p)
    parent = list(range(len(same)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    segments = []
    for t in triangles:
        a, b, c = (ids[i] for i in t)
        parent[root(a)] = root(b)
        parent[root(b)] = root(c)
        ends = []
        for i, j in ((a, b), (b, c), (c, a)):
            i, j = min(i, j), max(i, j)           # so that neighbouring triangles get exactly the same point
            (di, p), (dj, q) = side[i], side[j]
            if (di > 0) != (dj > 0):
                ends.append(p + (q - p) * (di / (di - dj)))
        if len(ends) == 2:
            segments.append((a, *ends))
    solids = {}
    for a, p, q in segments:
        solids.setdefault(root(a), []).append((p, q))
    return list(solids.values())


def fill(segments, across, up, low, high):
    """Quads that fill an outline, holes left open, between two heights. Works in horizontal strips, from corner to corner."""
    edges = []
    for p, q in segments:
        a, b = (p.dot(up), p.dot(across)), (q.dot(up), q.dot(across))
        if abs(a[0] - b[0]) > 1e-6:
            edges.append((*min(a, b), *max(a, b)))
    edges.sort()
    levels = [low]
    for v in sorted({v for e in edges for v in (e[0], e[2]) if low < v < high} | {high}):
        if v - levels[-1] > 1e-5:
            levels.append(v)
    quads, active, following = [], [], 0
    for bottom, top in zip(levels, levels[1:]):
        middle = (bottom + top) / 2
        while following < len(edges) and edges[following][0] < middle:
            active.append(edges[following])
            following += 1
        active = [e for e in active if e[2] > middle]
        found = sorted([u0 + (u1 - u0) * (v - v0) / (v1 - v0) for v in (middle, bottom, top)] for v0, u0, v1, u1 in active)
        for left, right in zip(found[::2], found[1::2]):
            quads.append(((left[1], bottom), (right[1], bottom), (right[2], top), (left[2], top)))
    return quads


def clip_polygon(polygon, limits):
    """The part of a convex polygon within the limits, given as (direction, position)."""
    for normal, position in limits:
        result = []
        for i, p in enumerate(polygon):
            q = polygon[i - 1]
            dp, dq = p.dot(normal) - position, q.dot(normal) - position
            if (dp > 0) != (dq > 0):
                result.append(q + (p - q) * (dq / (dq - dp)))
            if dp <= 0:
                result.append(p)
        polygon = result
        if len(polygon) < 3:
            return []
    return polygon


def clip_line(a, b, limits):
    for normal, position in limits:
        da, db = a.dot(normal) - position, b.dot(normal) - position
        if da > 0 and db > 0:
            return None
        if da > 0:
            a = a + (b - a) * (da / (da - db))
        elif db > 0:
            b = b + (a - b) * (db / (db - da))
    return a, b


def screen_colour(value):
    """Materials keep linear colours; what is painted on the screen takes sRGB."""
    value = min(1, max(0, value))
    return 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


class Cut:
    """The filled cuts of the pieces of a tab by the sides of its box."""

    def __init__(self, box):
        self.box, self.signature, self.sides = box, None, []

    def update(self, pieces):
        """Calculate the cuts again if any piece moved or changed. `pieces` are (object, IFC element)."""
        signature = [
            (o.session_uid, o.data.session_uid, len(o.data.vertices), tuple(map(tuple, o.matrix_world)), tuple(map(tuple, o.bound_box)))
            for o, _ in pieces
        ]
        if signature == self.signature:
            return False
        self.signature = signature
        planes = list(self.box.planes())
        found = [([], [], {}) for _ in planes]
        for obj, element in sorted(pieces, key=lambda piece: not any(piece[1].is_a(c) for c in SOLID)):
            box = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
            if any(min(p.dot(n) for p in box) > at for n, at, _ in planes):
                continue                          # outside the box
            crossed = [i for i, (n, at, _) in enumerate(planes) if max(p.dot(n) for p in box) > at]
            if not crossed:
                continue
            mesh = obj.data
            mesh.calc_loop_triangles()
            if len(mesh.loop_triangles) > MAX_TRIANGLES:
                continue
            points = [obj.matrix_world @ v.co for v in mesh.vertices]
            if not all(isfinite(c) for p in points for c in p):
                continue
            triangles = [tuple(t.vertices) for t in mesh.loop_triangles]
            colour = SOLID_COLOUR
            if not any(element.is_a(c) for c in SOLID):
                material = next((m for m in mesh.materials if m), None)
                colour = (*(screen_colour(c) for c in material.diffuse_color[:3]), 1) if material else (0.8, 0.8, 0.8, 1)
            for i in crossed:
                normal, at, axis = planes[i]
                limits = [(n, p) for n, p, other in planes if other != axis]
                corners, lines, _ = found[i]
                across, up = [k for k in range(3) if k != axis]
                u, v, low, high = self.box.axes[across], self.box.axes[up], self.box.low[up], self.box.high[up]
                base = normal * at
                for outline in section(points, triangles, normal, at):
                    for quad in fill(outline, u, v, low, high):
                        polygon = clip_polygon([base + u * x + v * y for x, y in quad], limits)
                        for k in range(1, len(polygon) - 1):
                            corners += [(polygon[0], colour), (polygon[k], colour), (polygon[k + 1], colour)]
                    for p, q in outline:
                        line = clip_line(p, q, limits)
                        if line:
                            lines += line
        self.sides = [[n, at, *data] for (n, at, _), data in zip(planes, found) if data[0] or data[1]]
        return True

    def draw(self, region, view):
        """Paint the sides turned to the viewer. The box is convex and all the rest is inside it, so they hide nothing in front."""
        eye = view.view_matrix.inverted()
        plain, line = gpu.shader.from_builtin("SMOOTH_COLOR"), gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")
        for normal, at, corners, lines, batches in self.sides:
            towards = eye.col[2].xyz.dot(normal) if view.view_perspective == "ORTHO" else eye.translation.dot(normal) - at
            if towards <= 1e-4:
                continue
            if not batches:
                if corners:
                    batches["fill"] = batch_for_shader(plain, "TRIS", {"pos": [p for p, _ in corners], "color": [c for _, c in corners]})
                if lines:
                    batches["line"] = batch_for_shader(line, "LINES", {"pos": lines})
            if "fill" in batches:
                batches["fill"].draw(plain)
            if "line" in batches:
                line.uniform_float("viewportSize", (region.width, region.height))
                line.uniform_float("lineWidth", 2.0 * bpy.context.preferences.system.ui_scale)
                line.uniform_float("color", LINE_COLOUR)
                batches["line"].draw(line)
        gpu.state.blend_set("NONE")


def draw_cuts():
    context = bpy.context
    cut = cuts.get(context.workspace.session_uid) if context.workspace else None
    view = context.region_data
    # Blender itself only cuts in these two display modes
    if cut is None or view is None or not view.use_clip_planes or context.space_data.shading.type not in ("SOLID", "WIREFRAME"):
        return
    try:
        cut.draw(context.region, view)
    except Exception as error:                    # an error here would repeat at each redraw
        cuts.pop(context.workspace.session_uid, None)
        print("ArqBoom Floor Viewer:", error)


def clip(area, box):
    """Cut the viewport by the box. Blender keeps what is on the positive side of each plane.

    Blender only cuts, and only lets its clipping tool run, in Solid and Wireframe. In the other display modes the planes
    are left ready, and the cut shows as soon as the user goes back to one of these two.
    """
    space = area.spaces.active
    view, mode = space.region_3d, space.shading.type
    if mode not in ("SOLID", "WIREFRAME"):
        space.shading.type = "SOLID"
    # Blender only accepts the planes after its own clipping tool ran, and paints grey the frame given to that tool.
    # So the tool gets a frame of one pixel, very far from the model.
    place = view.view_location.copy()
    view.view_location = place + view.view_rotation @ Vector((10_000, 0, 0))
    view.update()
    try:
        bpy.ops.view3d.clip_border(xmin=0, xmax=1, ymin=0, ymax=1)
    finally:
        view.view_location = place
        view.update()
        if space.shading.type != mode:
            space.shading.type = mode
    view.clip_planes = [(*-normal, at) for normal, at, _ in box.planes()]
    view.use_clip_planes = True


def drawing_look(workspace, space):
    """Flat colours and black edges on white, like a drawing, keeping what the user had to give it back later."""
    shading, overlay = space.shading, space.overlay
    if LOOK not in workspace:
        workspace[LOOK] = {
            "type": shading.type, "light": shading.light, "color_type": shading.color_type, "background_type": shading.background_type,
            "background_color": list(shading.background_color), "show_object_outline": shading.show_object_outline,
            "object_outline_color": list(shading.object_outline_color), "show_cavity": shading.show_cavity, "show_shadows": shading.show_shadows,
            "show_xray": shading.show_xray, "show_wireframes": overlay.show_wireframes, "wireframe_threshold": overlay.wireframe_threshold,
            "wireframe_opacity": overlay.wireframe_opacity, "show_floor": overlay.show_floor, "show_axis_x": overlay.show_axis_x,
            "show_axis_y": overlay.show_axis_y, "show_cursor": overlay.show_cursor,
        }
    shading.type, shading.light, shading.color_type = "SOLID", "FLAT", "MATERIAL"
    shading.background_type, shading.background_color = "VIEWPORT", (1, 1, 1)
    shading.show_object_outline, shading.object_outline_color = True, (0, 0, 0)
    shading.show_cavity = shading.show_shadows = shading.show_xray = False
    overlay.show_wireframes, overlay.wireframe_threshold, overlay.wireframe_opacity = True, 0.0, 1.0
    overlay.show_floor = overlay.show_axis_x = overlay.show_axis_y = overlay.show_cursor = False


def user_look(workspace, space):
    if LOOK not in workspace:
        return
    old, shading, overlay = workspace[LOOK].to_dict(), space.shading, space.overlay
    del workspace[LOOK]
    shading.type = "SOLID"                        # the settings below belong to this mode
    shading.light, shading.color_type = old["light"], old["color_type"]
    shading.background_type, shading.background_color = old["background_type"], old["background_color"]
    shading.show_object_outline, shading.object_outline_color = old["show_object_outline"], old["object_outline_color"]
    shading.show_cavity, shading.show_shadows, shading.show_xray = old["show_cavity"], old["show_shadows"], old["show_xray"]
    shading.type = old["type"]
    overlay.show_wireframes, overlay.wireframe_threshold = old["show_wireframes"], old["wireframe_threshold"]
    overlay.wireframe_opacity, overlay.show_floor = old["wireframe_opacity"], old["show_floor"]
    overlay.show_axis_x, overlay.show_axis_y, overlay.show_cursor = old["show_axis_x"], old["show_axis_y"], old["show_cursor"]


def close(workspace, space):
    """Take the cut out of the tab."""
    cuts.pop(workspace.session_uid, None)
    space.region_3d.use_clip_planes = False
    user_look(workspace, space)
