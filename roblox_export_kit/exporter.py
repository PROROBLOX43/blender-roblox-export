"""Export with Roblox's recommended settings and write a manifest next to the file.

FBX settings follow https://create.roblox.com/docs/art/blender#export-settings and
https://create.roblox.com/docs/art/modeling/export-requirements :
Apply Scalings = FBX Unit Scale, Forward = Z, Up = Y, Path Mode = Copy + Embed Textures,
no leaf bones, bake animation only when exporting animation.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional

import bpy

from .checks import Report, Settings, run_checks


def safe_filename(name: str) -> str:
    name = re.sub(r"[^\w\-. ]+", "_", name).strip(" .")
    return name or "export"


def _select_only(objects: Iterable[bpy.types.Object], context) -> None:
    for o in context.view_layer.objects:
        o.select_set(False)
    objs = list(objects)
    for o in objs:
        o.select_set(True)
    if objs:
        context.view_layer.objects.active = objs[0]


def export_fbx(path: str, objects: List[bpy.types.Object], context, with_animation: bool = False) -> None:
    _select_only(objects, context)
    bpy.ops.export_scene.fbx(
        filepath=path,
        use_selection=True,
        object_types={"MESH", "ARMATURE", "EMPTY"},
        use_mesh_modifiers=True,
        apply_scale_options="FBX_SCALE_UNITS",
        global_scale=1.0,
        apply_unit_scale=True,
        axis_forward="Z",
        axis_up="Y",
        path_mode="COPY",
        embed_textures=True,
        add_leaf_bones=False,
        bake_anim=with_animation,
    )


def export_glb(path: str, objects: List[bpy.types.Object], context, with_animation: bool = False) -> None:
    _select_only(objects, context)
    kwargs = dict(filepath=path, use_selection=True, export_format="GLB", export_yup=True, export_apply=True)
    props = bpy.ops.export_scene.gltf.get_rna_type().properties
    if "export_animations" in props:
        kwargs["export_animations"] = with_animation
    bpy.ops.export_scene.gltf(**kwargs)


def _with_children(objects: Iterable[bpy.types.Object]) -> List[bpy.types.Object]:
    out: Dict[str, bpy.types.Object] = {}
    for o in objects:
        out[o.name] = o
        for c in o.children_recursive:
            out[c.name] = c
    return list(out.values())


def export_objects(objects: Iterable[bpy.types.Object], directory: str, name: str, *,
                   fmt: str = "FBX", mode: str = "COMBINED", with_animation: bool = False,
                   settings: Optional[Settings] = None, allow_errors: bool = False,
                   write_manifest: bool = True, context=None) -> dict:
    """Validate and export.

    mode: COMBINED   -> one file with everything (the default: one import in Studio)
          PER_OBJECT -> one file per top-level object (handy for asset packs)
    Returns a dict with the files written and the validation report.
    Raises RuntimeError if there are validation errors and allow_errors is False.
    """
    context = context or bpy.context
    objs = _with_children(objects)
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    report: Report = run_checks(objs, settings, context)
    if report.errors and not allow_errors:
        lines = "\n".join(f"- {i.object_name}: {i.message}" for i in report.errors)
        raise RuntimeError(f"Export blocked by {len(report.errors)} error(s):\n{lines}")

    os.makedirs(directory, exist_ok=True)
    ext = ".fbx" if fmt == "FBX" else ".glb"
    exporter = export_fbx if fmt == "FBX" else export_glb
    previous_selection = [o for o in context.selected_objects]
    previous_active = context.view_layer.objects.active
    files = []
    try:
        if mode == "PER_OBJECT":
            roots = [o for o in objs if o.parent is None or o.parent not in objs]
            for root in roots:
                path = os.path.join(directory, safe_filename(root.name) + ext)
                exporter(path, _with_children([root]), context, with_animation)
                files.append(path)
        else:
            path = os.path.join(directory, safe_filename(name) + ext)
            exporter(path, objs, context, with_animation)
            files.append(path)
    finally:
        _select_only(previous_selection, context)
        if previous_active and previous_active.name in context.view_layer.objects:
            context.view_layer.objects.active = previous_active

    result = {
        "files": files,
        "format": fmt,
        "mode": mode,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "blender": bpy.app.version_string,
        "summary": report.summary(),
        "total_triangles": report.total_triangles,
        "objects": report.objects,
        "issues": [i.as_dict() for i in report.sorted()],
        "studio_import": {
            "note": "In Studio's 3D Importer keep the defaults: 1 Blender unit = 1 stud, orientation preserved.",
            "file_transform": {"world_forward": "Front", "world_up": "Top"},
            "file_geometry": {"scale_unit": "Stud"},
        },
    }
    if write_manifest:
        manifest_path = os.path.join(directory, safe_filename(name) + ".manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        result["manifest"] = manifest_path
    return result
