# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes a small made-up building to test the add-on. Usage: make_sample.py OUT.ifc [IFC4|IFC2X3] [storeys] [mm|m] [rooms|norooms] [extra pieces per storey]"""
import sys

import numpy as np
import ifcopenshell.api as api

out, schema, count, unit, rooms, extra = (sys.argv[1:] + ["IFC4", "3", "mm", "rooms", "0"][len(sys.argv) - 2:])[:6]
count, extra = int(count), int(extra)
H = 3.0
f = api.run("project.create_file", version=schema)
project = api.run("root.create_entity", f, ifc_class="IfcProject", name="Sample building")
length = api.run("unit.add_si_unit", f, unit_type="LENGTHUNIT", **({"prefix": "MILLI"} if unit == "mm" else {}))
api.run("unit.assign_unit", f, units=[length])
model = api.run("context.add_context", f, context_type="Model")
body = api.run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model)
site = api.run("root.create_entity", f, ifc_class="IfcSite", name="Site")
building = api.run("root.create_entity", f, ifc_class="IfcBuilding", name="Building")
api.run("aggregate.assign_object", f, products=[site], relating_object=project)
api.run("aggregate.assign_object", f, products=[building], relating_object=site)
api.run("geometry.edit_object_placement", f, product=site)
api.run("geometry.edit_object_placement", f, product=building)


def box(cls, name, storey, size, at, predefined=None, turn=False):
    e = api.run("root.create_entity", f, ifc_class=cls, name=name, **({"predefined_type": predefined} if predefined else {}))
    rep = api.run("geometry.add_wall_representation", f, context=body, length=size[0], thickness=size[1], height=size[2])
    api.run("geometry.assign_representation", f, product=e, representation=rep)
    m = np.eye(4)
    if turn:
        m[:2, :2] = [[0, -1], [1, 0]]
    m[:3, 3] = at
    api.run("spatial.assign_container", f, products=[e], relating_structure=storey)
    api.run("geometry.edit_object_placement", f, product=e, matrix=m, is_si=True)
    return e


for i in range(count + 1):
    z = i * H
    # storeys 1 and 2 share a name on purpose
    name = "Roof" if i == count else "Ground floor" if i == 0 else "Typical floor" if i < 3 else f"Floor {i}"
    s = api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name=name)
    s.Elevation = z * (1000 if unit == "mm" else 1)
    api.run("aggregate.assign_object", f, products=[s], relating_object=building)
    m = np.eye(4)
    m[2, 3] = z
    api.run("geometry.edit_object_placement", f, product=s, matrix=m, is_si=True)
    if i == count:
        box("IfcSlab", "Roof slab", s, (8.6, 6.6, 0.2), (-0.3, -0.3, z), "ROOF")
        box("IfcWall", "Parapet", s, (8, 0.15, 0.6), (0, 0, z + 0.2))
        continue
    box("IfcSlab", "Slab", s, (8, 6, 0.2), (0, 0, z - 0.2), "FLOOR")
    box("IfcWall", "South wall", s, (8, 0.15, 2.8), (0, 0, z))
    box("IfcWall", "North wall", s, (8, 0.15, 2.8), (0, 5.85, z))
    box("IfcWall", "West wall", s, (5.7, 0.15, 2.8), (0.15, 0.15, z), turn=True)
    box("IfcWall", "East wall", s, (5.7, 0.15, 2.8), (8, 0.15, z), turn=True)
    box("IfcWall", "Partition", s, (5.7, 0.1, 2.8), (3.2 + i % 3, 0.15, z), turn=True)
    box("IfcFurnishingElement", "Table", s, (1.6, 0.9, 0.75), (5.6, 2.4, z))
    box("IfcCovering", "Ceiling", s, (7.7, 5.7, 0.02), (0.15, 0.15, z + 2.6), "CEILING")
    if rooms == "rooms":
        x = 3.2 + i % 3
        for number, name, start, end in ((1, "Bedroom", 0.15, x - 0.1), (2, "Living room", x, 7.85)):
            space = api.run("root.create_entity", f, ifc_class="IfcSpace", name=f"{i}0{number}")
            space.LongName = name
            rep = api.run("geometry.add_wall_representation", f, context=body, length=end - start, thickness=5.7, height=2.6)
            api.run("geometry.assign_representation", f, product=space, representation=rep)
            api.run("aggregate.assign_object", f, products=[space], relating_object=s)
            m = np.eye(4)
            m[:3, 3] = (start, 0.15, z)
            api.run("geometry.edit_object_placement", f, product=space, matrix=m, is_si=True)
        box("IfcFurnishingElement", "Bed", s, (1.4, 1.9, 0.5), (0.6, 3.4, z))
    for k in range(extra):
        box("IfcFurnishingElement", f"Box {k}", s, (0.05, 0.05, 0.05), (0.3 + k % 60 * 0.12, 0.3 + k // 60 % 40 * 0.13, z + 0.6 + k // 2400 * 0.1))
    if i == 0:
        box("IfcColumn", "Tall column", s, (0.3, 0.3, H * count), (1, 1, z))
f.write(out)
