"""Roblox Export Kit: check and export Blender models for Roblox in one click.

Sidebar (N) > Roblox tab:
  1. Check        validates the selection against Roblox's mesh rules
  2. Fix          applies rotation/scale, centres wheel/door pivots
  3. Export       one combined FBX/GLB with Roblox's recommended settings + a manifest
"""

bl_info = {
    "name": "Roblox Export Kit",
    "author": "QuartzGamesStudios",
    "version": (0, 1, 0),
    "blender": (3, 6, 0),
    "location": "3D Viewport > Sidebar (N) > Roblox",
    "description": "Validate models against Roblox's rules and export them in one click with the right scale and axes",
    "doc_url": "https://github.com/PROROBLOX43/blender-roblox-export",
    "category": "Import-Export",
}

import os

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty,
                       PointerProperty, StringProperty)

from . import checks, exporter, fixes


# ---------------------------------------------------------------- data

class RBX_IssueItem(bpy.types.PropertyGroup):
    severity: StringProperty()
    object_name: StringProperty()
    code: StringProperty()
    message: StringProperty()
    fixable: BoolProperty()


class RBX_Settings(bpy.types.PropertyGroup):
    scope: EnumProperty(name="Export", items=[
        ("SELECTED", "Selected", "Selected objects and their children"),
        ("COLLECTION", "Collection", "Everything in one collection"),
    ], default="SELECTED")
    collection: PointerProperty(name="Collection", type=bpy.types.Collection)
    directory: StringProperty(name="Folder", subtype="DIR_PATH", default="//roblox_export/")
    name: StringProperty(name="File name", default="", description="Defaults to the .blend file name")
    fmt: EnumProperty(name="Format", items=[
        ("FBX", "FBX", "Roblox's classic format. Exported with FBX Unit Scale, Z forward, Y up, embedded textures"),
        ("GLB", "glTF (.glb)", "Also supported by Studio; needs no scale tweaks"),
    ], default="FBX")
    mode: EnumProperty(name="Files", items=[
        ("COMBINED", "One combined file", "Everything in one file: a single import in Studio"),
        ("PER_OBJECT", "One file per object", "A file for each top-level object (asset packs)"),
    ], default="COMBINED")
    with_animation: BoolProperty(name="Include animation", default=False)
    allow_errors: BoolProperty(name="Export even with errors", default=False)
    triangle_limit: IntProperty(name="Triangle limit", default=checks.ROBLOX_TRIANGLE_LIMIT, min=100)
    gap_tolerance: FloatProperty(name="Floating gap", default=0.01, min=0.0, precision=3,
                                 description="Pieces further apart than this (studs) count as floating")
    check_islands: BoolProperty(name="Check loose pieces inside meshes", default=True)
    summary: StringProperty(default="")
    issues: CollectionProperty(type=RBX_IssueItem)
    issue_index: IntProperty(default=0)
    last_export: StringProperty(default="")


def _settings(context) -> RBX_Settings:
    return context.scene.roblox_export_kit


def _targets(context):
    s = _settings(context)
    if s.scope == "COLLECTION":
        if not s.collection:
            return []
        return list(s.collection.all_objects)
    return list(context.selected_objects)


def _check_settings(s: RBX_Settings) -> checks.Settings:
    return checks.Settings(triangle_limit=s.triangle_limit, gap_tolerance=s.gap_tolerance,
                           check_floating_islands=s.check_islands)


def _store(s: RBX_Settings, report: checks.Report) -> None:
    s.issues.clear()
    for issue in report.sorted():
        item = s.issues.add()
        item.severity = issue.severity
        item.object_name = issue.object_name
        item.code = issue.code
        item.message = issue.message
        item.fixable = issue.fixable
    s.summary = report.summary()


# ---------------------------------------------------------------- operators

class RBX_OT_check(bpy.types.Operator):
    bl_idname = "roblox_export_kit.check"
    bl_label = "Check for Roblox"
    bl_description = "Check the objects against Roblox's mesh rules"

    def execute(self, context):
        s = _settings(context)
        objs = exporter._with_children(_targets(context))
        report = checks.run_checks(objs, _check_settings(s), context)
        _store(s, report)
        level = {"ERROR"} if report.errors else ({"WARNING"} if report.warnings else {"INFO"})
        self.report(level, report.summary())
        return {"FINISHED"}


class RBX_OT_select_issue(bpy.types.Operator):
    bl_idname = "roblox_export_kit.select_issue"
    bl_label = "Select"
    bl_description = "Select and frame this object"
    object_name: StringProperty()

    def execute(self, context):
        obj = bpy.data.objects.get(self.object_name)
        if not obj:
            return {"CANCELLED"}
        for o in context.view_layer.objects:
            o.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        try:
            bpy.ops.view3d.view_selected()
        except RuntimeError:
            pass
        return {"FINISHED"}


class RBX_OT_apply_transforms(bpy.types.Operator):
    bl_idname = "roblox_export_kit.apply_transforms"
    bl_label = "Apply Rotation & Scale"
    bl_description = "Bake rotation and scale into the meshes (fixes negative scale too)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        done = fixes.apply_rotation_scale(exporter._with_children(_targets(context)))
        self.report({"INFO"}, f"Applied transforms on {len(done)} object(s)")
        bpy.ops.roblox_export_kit.check()
        return {"FINISHED"}


class RBX_OT_center_pivots(bpy.types.Operator):
    bl_idname = "roblox_export_kit.center_pivots"
    bl_label = "Centre Pivots"
    bl_description = "Move origins to the centre of each object (wheels, doors, rotors spin around it in Roblox)"
    bl_options = {"REGISTER", "UNDO"}
    only_named: BoolProperty(name="Only wheels/doors/rotors", default=True)

    def execute(self, context):
        objs = exporter._with_children(_targets(context))
        if self.only_named:
            objs = [o for o in objs if checks.PIVOT_NAME_PATTERN.search(o.name)]
        done = fixes.center_pivots(objs)
        self.report({"INFO"}, f"Centred {len(done)} pivot(s)")
        bpy.ops.roblox_export_kit.check()
        return {"FINISHED"}


class RBX_OT_export(bpy.types.Operator):
    bl_idname = "roblox_export_kit.export"
    bl_label = "Export for Roblox"
    bl_description = "Check, then export with Roblox's recommended settings"

    def execute(self, context):
        s = _settings(context)
        objs = _targets(context)
        if not objs:
            self.report({"ERROR"}, "Nothing to export: select objects or pick a collection")
            return {"CANCELLED"}
        directory = bpy.path.abspath(s.directory or "//roblox_export/")
        if directory.startswith("//") or not os.path.isabs(directory):
            self.report({"ERROR"}, "Save the .blend file first, or choose an absolute export folder")
            return {"CANCELLED"}
        name = s.name or (bpy.path.display_name_from_filepath(bpy.data.filepath) or "RobloxExport")
        try:
            result = exporter.export_objects(objs, directory, name, fmt=s.fmt, mode=s.mode,
                                             with_animation=s.with_animation, settings=_check_settings(s),
                                             allow_errors=s.allow_errors, context=context)
        except RuntimeError as e:
            bpy.ops.roblox_export_kit.check()
            self.report({"ERROR"}, str(e).splitlines()[0] + " (see the list in the Roblox panel)")
            return {"CANCELLED"}
        s.last_export = "\n".join(result["files"])
        self.report({"INFO"}, f"Exported {len(result['files'])} file(s) to {directory}")
        return {"FINISHED"}


# ---------------------------------------------------------------- UI

ICONS = {"ERROR": "CANCEL", "WARNING": "ERROR", "INFO": "INFO"}


class RBX_UL_issues(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=f"{item.object_name}: {item.message}", icon=ICONS.get(item.severity, "DOT"))
        if item.object_name and not item.object_name.startswith("<"):
            op = row.operator("roblox_export_kit.select_issue", text="", icon="RESTRICT_SELECT_OFF")
            op.object_name = item.object_name


class RBX_PT_panel(bpy.types.Panel):
    bl_label = "Roblox Export Kit"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Roblox"

    def draw(self, context):
        s = _settings(context)
        layout = self.layout

        col = layout.column(align=True)
        col.prop(s, "scope", expand=True)
        if s.scope == "COLLECTION":
            col.prop(s, "collection", text="")
        else:
            col.label(text=f"{len(context.selected_objects)} selected", icon="RESTRICT_SELECT_OFF")

        box = layout.box()
        box.label(text="1. Check", icon="VIEWZOOM")
        box.operator("roblox_export_kit.check", icon="CHECKMARK")
        if s.summary:
            box.label(text=s.summary)
        if len(s.issues):
            box.template_list("RBX_UL_issues", "", s, "issues", s, "issue_index", rows=4)

        box = layout.box()
        box.label(text="2. Fix", icon="TOOL_SETTINGS")
        row = box.row(align=True)
        row.operator("roblox_export_kit.apply_transforms", icon="CON_SIZELIKE")
        row.operator("roblox_export_kit.center_pivots", icon="PIVOT_BOUNDBOX")

        box = layout.box()
        box.label(text="3. Export", icon="EXPORT")
        box.prop(s, "fmt")
        box.prop(s, "mode", text="")
        box.prop(s, "directory")
        box.prop(s, "name")
        box.prop(s, "with_animation")
        box.prop(s, "allow_errors")
        box.operator("roblox_export_kit.export", icon="EXPORT")
        if s.last_export:
            for line in s.last_export.splitlines()[:4]:
                box.label(text=os.path.basename(line), icon="FILE")


class RBX_PT_options(bpy.types.Panel):
    bl_label = "Check Options"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Roblox"
    bl_parent_id = "RBX_PT_panel"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        s = _settings(context)
        self.layout.prop(s, "triangle_limit")
        self.layout.prop(s, "gap_tolerance")
        self.layout.prop(s, "check_islands")


CLASSES = (RBX_IssueItem, RBX_Settings, RBX_OT_check, RBX_OT_select_issue, RBX_OT_apply_transforms,
           RBX_OT_center_pivots, RBX_OT_export, RBX_UL_issues, RBX_PT_panel, RBX_PT_options)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.roblox_export_kit = PointerProperty(type=RBX_Settings)


def unregister():
    del bpy.types.Scene.roblox_export_kit
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
