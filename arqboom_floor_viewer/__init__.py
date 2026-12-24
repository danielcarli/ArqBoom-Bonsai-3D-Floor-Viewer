# SPDX-FileCopyrightText: 2026 ArqBoom
# SPDX-License-Identifier: GPL-3.0-or-later
"""ArqBoom Bonsai 3D Floor Viewer: one Blender tab (workspace) per storey of the IFC project open in Bonsai.

Each tab uses Blender's local view. There is a single model, so an edit made in one tab shows in all of them.
Nothing is written to the IFC file.
"""
from math import radians

import bpy
from bpy.app.translations import pgettext_iface as iface_, pgettext_rpt as rpt_
from mathutils import Euler, Vector

KEY = "arqboom_floor_viewer"      # custom property of our workspaces: storey GlobalId, or WHOLE
WHOLE = "WHOLE"
MAX_LOCAL_VIEWS = 16              # Blender's limit of local views open at the same time
MIN_STOREY_HEIGHT = 1.5           # m; closer levels (split level, slab level) are not "the storey above"
CROSSING = 0.5                    # m a piece may rise past the storey above and still be shown
CROSSING_TOP = 1.2                # m, same, when the storey above is the last one (usually the roof)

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


def view_area(screens):
    """The largest 3D viewport of the screens."""
    areas = [a for s in screens for a in s.areas if a.type == "VIEW_3D"]
    return max(areas, key=lambda a: a.width * a.height, default=None)


def find_view(key):
    return next((w for w in bpy.data.workspaces if w.get(KEY) == key), None)


def free_local_views():
    used = sum(
        1
        for w in bpy.data.workspaces if not w.get(KEY)
        for s in w.screens for a in s.areas if a.type == "VIEW_3D" and a.spaces.active.local_view
    )
    return max(0, MAX_LOCAL_VIEWS - used)


def build_view(window, storeys):
    """Isolate the storey of the window's current tab. Returns False when it could not be done."""
    key, area = window.workspace.get(KEY), view_area([window.screen])
    if area is None:
        return False
    space = area.spaces.active
    region = next(r for r in area.regions if r.type == "WINDOW")
    layer = window.view_layer
    selected, active = [o for o in layer.objects if o.select_get()], layer.objects.active
    with bpy.context.temp_override(window=window, area=area, region=region, space_data=space):
        if bpy.context.mode != "OBJECT":
            return False
        if space.local_view:
            bpy.ops.view3d.localview(frame_selected=False)
        targets = [o for o in layer.objects if o.visible_get() and (key == WHOLE or storeys.of(o) == key)]
        for o in selected:
            o.select_set(False)
        for o in targets:
            o.select_set(True)
        try:
            space.region_3d.view_perspective = "PERSP"
            angles = (62, 0, -28) if key == WHOLE else (38, 0, 0)
            space.region_3d.view_rotation = Euler([radians(a) for a in angles]).to_quaternion()
            if targets:
                if key != WHOLE:
                    bpy.ops.view3d.localview(frame_selected=False)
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


class ARQBOOM_OT_create_floor_views(bpy.types.Operator):
    bl_idname = "arqboom.create_floor_views"
    bl_label = "Create Floor Views"
    bl_description = "Create one tab for the whole project and one for each storey of the open project"

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and bonsai_tool() is not None

    def execute(self, context):
        self.storeys = Storeys(bonsai_tool())
        keys = list(self.storeys.names)
        self.skipped = len(keys) - free_local_views()
        if self.skipped > 0:
            keys = keys[:-self.skipped]
        self.queue = keys[::-1] + [WHOLE]         # backwards: each finished tab goes to the front of the list
        self.empty = []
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
        # a change of tab only takes effect on the next redraw, hence one step per timer tick
        if event.type != "TIMER":
            return {"RUNNING_MODAL"}
        window = self.window
        if not self.queue:
            context.window_manager.event_timer_remove(self.timer)
            window.workspace = find_view(WHOLE)
            if self.skipped > 0:
                self.report({"WARNING"}, rpt_("Blender allows 16 isolated views at a time: {} storeys were left out").format(self.skipped))
            elif self.empty:
                self.report({"WARNING"}, rpt_("Storeys with nothing to show: {}").format(", ".join(self.empty)))
            else:
                self.report({"INFO"}, rpt_("Floor views ready: click the tabs at the top of the window"))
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
            self.step = 3 if view else 1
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
                view.name = iface_("Whole project") if key == WHOLE else self.storeys.names[key]
                window.workspace = view
                self.step = 3
        elif window.workspace.get(KEY) == key:
            if not build_view(window, self.storeys) and key != WHOLE:
                self.empty.append(self.storeys.names[key])
            bpy.ops.workspace.reorder_to_front()
            self.queue.pop(0)
            self.step = self.waited = 0
        return {"RUNNING_MODAL"}


class ARQBOOM_OT_update_floor_view(bpy.types.Operator):
    bl_idname = "arqboom.update_floor_view"
    bl_label = "Update This View"
    bl_description = "Build the view of this tab's storey again"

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


def draw_menu(self, context):
    self.layout.menu("ARQBOOM_MT_floors")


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
    ("*", "Build the view of this tab's storey again"): "Monta de novo a vista do andar desta aba",
    ("*", "No tab with a 3D viewport was found"): "Nenhuma aba com vista 3D foi encontrada",
    ("*", "Blender allows 16 isolated views at a time: {} storeys were left out"):
        "O Blender aceita 16 vistas isoladas ao mesmo tempo: {} andares ficaram de fora",
    ("*", "Storeys with nothing to show: {}"): "Andares sem nada para mostrar: {}",
    ("*", "Floor views ready: click the tabs at the top of the window"): "Vistas prontas: clique nas abas no alto da tela",
    ("*", "Blender did not switch tabs, please try again"): "O Blender não trocou de aba, tente de novo",
    ("*", "This view has nothing to show in the open project"): "Esta vista não tem nada para mostrar no projeto aberto",
}

CLASSES = (ARQBOOM_OT_create_floor_views, ARQBOOM_OT_update_floor_view, ARQBOOM_MT_floors)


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
