# SPDX-FileCopyrightText: 2026 ArqBoom
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the user chose to hide in each view, piece by piece or by category.

The choice belongs to the view: each floor and each room has its own. It is kept in the tab, never in the IFC file, and
the pieces are only taken out of that viewport, so they stay visible everywhere else.
"""
HIDDEN = "arqboom_hidden"         # custom property of the tab: {view: {"pieces": GlobalIds, "kinds": kinds, "ceilings": shown}}
CEILINGS = "ceilings"
OTHER = "other"

# (kind, name in the panel, IFC classes); the first one that fits counts
KINDS = (
    ("walls", "Walls", ("IfcWall", "IfcCurtainWall")),
    ("doors", "Doors", ("IfcDoor",)),
    ("windows", "Windows", ("IfcWindow",)),
    ("slabs", "Slabs", ("IfcSlab",)),
    (CEILINGS, "Ceilings and coves", ()),
    ("finishes", "Finishes", ("IfcCovering",)),
    ("structure", "Columns and beams", ("IfcColumn", "IfcBeam", "IfcMember", "IfcPlate", "IfcFooting")),
    ("stairs", "Stairs and railings", ("IfcStair", "IfcStairFlight", "IfcRamp", "IfcRampFlight", "IfcRailing")),
    ("furniture", "Furniture", ("IfcFurnishingElement",)),
    ("sanitary", "Plumbing fixtures", ("IfcSanitaryTerminal", "IfcWasteTerminal", "IfcValve", "IfcTank", "IfcPump")),
    ("pipes", "Pipes", ("IfcPipeSegment", "IfcPipeFitting")),
    ("ducts", "Ducts and chimneys", ("IfcDuctSegment", "IfcDuctFitting", "IfcAirTerminal", "IfcFan", "IfcChimney")),
    ("lights", "Lighting", ("IfcLightFixture", "IfcLamp")),
    ("electrical", "Electrical", (
        "IfcOutlet", "IfcSwitchingDevice", "IfcCableCarrierSegment", "IfcCableCarrierFitting", "IfcCableSegment", "IfcCableFitting",
        "IfcJunctionBox", "IfcElectricDistributionBoard", "IfcProtectiveDevice", "IfcTransformer", "IfcElectricFlowStorageDevice",
    )),
    ("appliances", "Appliances", ("IfcElectricAppliance", "IfcAudioVisualAppliance", "IfcSpaceHeater", "IfcUnitaryEquipment", "IfcBurner")),
    (OTHER, "Other pieces", ()),
)


def is_ceiling(element):
    import ifcopenshell.util.element as util

    return element.is_a("IfcCovering") and util.get_predefined_type(element) == "CEILING"


def kind_of(element):
    if is_ceiling(element):
        return CEILINGS
    return next((kind for kind, _, classes in KINDS if any(element.is_a(c) for c in classes)), OTHER)


class Choice:
    """What is hidden in one view of a tab. Ceilings start hidden, everything else starts visible."""

    def __init__(self, workspace, view):
        self.workspace, self.view = workspace, view
        stored = workspace[HIDDEN].to_dict().get(view, {}) if HIDDEN in workspace else {}
        self.pieces, self.kinds = set(stored.get("pieces", "").split()), set(stored.get("kinds", "").split())
        self.ceilings = bool(stored.get("ceilings", False))

    def save(self):
        everything = workspace_choices(self.workspace)
        everything.pop(self.view, None)
        if self:
            everything[self.view] = {"pieces": " ".join(sorted(self.pieces)), "kinds": " ".join(sorted(self.kinds)), "ceilings": self.ceilings}
        self.workspace[HIDDEN] = everything

    def __bool__(self):
        return bool(self.pieces or self.kinds or self.ceilings)

    def hides(self, element):
        return element.GlobalId in self.pieces or bool(self.kinds) and kind_of(element) in self.kinds


def workspace_choices(workspace):
    return workspace[HIDDEN].to_dict() if HIDDEN in workspace else {}
