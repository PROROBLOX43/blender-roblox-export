"""Pre-export checks for Roblox. Pure bpy/bmesh, no UI, so it can be tested headlessly.

Every check returns Issue objects. Severity:
  ERROR   - will break in Roblox or look obviously wrong (e.g. over 20,000 triangles, floating part)
  WARNING - likely problem worth fixing (unapplied scale, holes, wheel pivot off-centre)
  INFO    - good to know (n-gons, split by materials)

Limits follow Roblox's mesh specifications:
https://create.roblox.com/docs/art/modeling/specifications
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import bmesh
import bpy
from mathutils import Vector

ERROR = "ERROR"
WARNING = "WARNING"
INFO = "INFO"
SEVERITY_ORDER = {ERROR: 0, WARNING: 1, INFO: 2}

ROBLOX_TRIANGLE_LIMIT = 20000
PIVOT_NAME_PATTERN = re.compile(r"wheel|tire|tyre|rim|door|hinge|propeller|rotor|fan|lid", re.IGNORECASE)
DEFAULT_NAME_PATTERN = re.compile(r"^(Cube|Sphere|Cylinder|Plane|Cone|Torus|Circle|Icosphere|Mesh|Object)(\.\d+)?$")


@dataclass
class Issue:
    severity: str
    object_name: str
    code: str
    message: str
    fixable: bool = False

    def as_dict(self) -> dict:
        return {"severity": self.severity, "object": self.object_name, "code": self.code,
                "message": self.message, "fixable": self.fixable}


@dataclass
class Settings:
    triangle_limit: int = ROBLOX_TRIANGLE_LIMIT
    gap_tolerance: float = 0.01  # studs; pieces further apart than this are "floating"
    check_floating_objects: bool = True
    check_floating_islands: bool = True
    min_thickness: float = 0.001
    pivot_tolerance: float = 0.02  # fraction of the object's size


@dataclass
class Report:
    issues: List[Issue] = field(default_factory=list)
    objects: List[dict] = field(default_factory=list)
    total_triangles: int = 0

    @property
    def errors(self) -> List[Issue]:
        return [i for i in self.issues if i.severity == ERROR]

    @property
    def warnings(self) -> List[Issue]:
        return [i for i in self.issues if i.severity == WARNING]

    def sorted(self) -> List[Issue]:
        return sorted(self.issues, key=lambda i: (SEVERITY_ORDER[i.severity], i.object_name, i.code))

    def summary(self) -> str:
        return (f"{len(self.objects)} object(s), {self.total_triangles:,} triangles: "
                f"{len(self.errors)} error(s), {len(self.warnings)} warning(s), "
                f"{len(self.issues) - len(self.errors) - len(self.warnings)} note(s)")


# ---------------------------------------------------------------- geometry helpers

def evaluated_mesh_stats(obj: bpy.types.Object, depsgraph) -> Tuple[int, int, int, bool]:
    """(triangles, ngons, non_manifold_edges, has_geometry) of the object as it will export (modifiers applied)."""
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    try:
        triangles = sum(len(p.vertices) - 2 for p in mesh.polygons)
        ngons = sum(1 for p in mesh.polygons if len(p.vertices) > 4)
        bm = bmesh.new()
        bm.from_mesh(mesh)
        non_manifold = sum(1 for e in bm.edges if not e.is_manifold and not e.is_wire)
        bm.free()
        return triangles, ngons, non_manifold, len(mesh.polygons) > 0
    finally:
        eval_obj.to_mesh_clear()


def world_bounds(obj: bpy.types.Object) -> Tuple[Vector, Vector]:
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    lo = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
    hi = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
    return lo, hi


def boxes_touch(a: Tuple[Vector, Vector], b: Tuple[Vector, Vector], tolerance: float) -> bool:
    return all(a[0][i] - tolerance <= b[1][i] and b[0][i] - tolerance <= a[1][i] for i in range(3))


def box_gap(a: Tuple[Vector, Vector], b: Tuple[Vector, Vector]) -> float:
    """Shortest distance between two axis-aligned boxes (0 if they overlap)."""
    d = Vector((max(0.0, a[0][i] - b[1][i], b[0][i] - a[1][i]) for i in range(3)))
    return d.length


def connected_groups(boxes: Sequence[Tuple[Vector, Vector]], tolerance: float) -> List[List[int]]:
    """Group boxes that touch (directly or through a chain of other boxes)."""
    n = len(boxes)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            if boxes_touch(boxes[i], boxes[j], tolerance):
                parent[find(i)] = find(j)
    groups: Dict[int, List[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=len, reverse=True)


def island_boxes(obj: bpy.types.Object, depsgraph) -> List[Tuple[Vector, Vector]]:
    """World-space bounding box of every separate piece (linked faces) of a mesh."""
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    try:
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        seen = set()
        boxes = []
        mw = obj.matrix_world
        for face in bm.faces:
            if face.index in seen:
                continue
            stack = [face]
            seen.add(face.index)
            verts = set()
            while stack:
                f = stack.pop()
                for v in f.verts:
                    verts.add(v)
                for e in f.edges:
                    for nf in e.link_faces:
                        if nf.index not in seen:
                            seen.add(nf.index)
                            stack.append(nf)
            pts = [mw @ v.co for v in verts]
            lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
            hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
            boxes.append((lo, hi))
        bm.free()
        return boxes
    finally:
        eval_obj.to_mesh_clear()


def material_needs_uvs(mat: Optional[bpy.types.Material]) -> bool:
    if not mat or not mat.node_tree:
        return False
    return any(n.type == "TEX_IMAGE" and n.image for n in mat.node_tree.nodes)


def missing_images(mat: Optional[bpy.types.Material]) -> List[str]:
    if not mat or not mat.node_tree:
        return []
    out = []
    for n in mat.node_tree.nodes:
        if n.type == "TEX_IMAGE" and n.image:
            img = n.image
            if img.packed_file is None and img.source == "FILE":
                path = bpy.path.abspath(img.filepath)
                if not path or not os.path.exists(path):
                    out.append(img.name)
    return out


# ---------------------------------------------------------------- main entry point

def run_checks(objects: Iterable[bpy.types.Object], settings: Optional[Settings] = None,
               context=None) -> Report:
    settings = settings or Settings()
    context = context or bpy.context
    depsgraph = context.evaluated_depsgraph_get()
    report = Report()
    meshes = [o for o in objects if o.type == "MESH"]

    scene = context.scene
    if abs(scene.unit_settings.scale_length - 1.0) > 1e-6:
        report.issues.append(Issue(WARNING, "<scene>", "unit_scale",
                                   f"Scene Unit Scale is {scene.unit_settings.scale_length:g}. Roblox's recommended "
                                   "FBX export (FBX Unit Scale) expects 1.0, so the model may import at the wrong size."))
    if not meshes:
        report.issues.append(Issue(ERROR, "<selection>", "no_meshes", "Nothing to export: select at least one mesh."))
        return report

    names = [o.name for o in meshes]
    for name in {n for n in names if names.count(n) > 1}:
        report.issues.append(Issue(WARNING, name, "duplicate_name", "Two objects share this name; Roblox parts will be hard to tell apart."))

    boxes = []
    for obj in meshes:
        triangles, ngons, non_manifold, has_geo = evaluated_mesh_stats(obj, depsgraph)
        lo, hi = world_bounds(obj)
        boxes.append((lo, hi))
        dims = hi - lo
        report.total_triangles += triangles
        report.objects.append({
            "name": obj.name,
            "triangles": triangles,
            "size_studs": [round(dims.x, 3), round(dims.z, 3), round(dims.y, 3)],  # Roblox X, Y(up), Z
            "materials": [s.material.name for s in obj.material_slots if s.material],
            "pivot": [round(v, 3) for v in obj.matrix_world.translation],
        })

        if not has_geo:
            report.issues.append(Issue(WARNING, obj.name, "empty_mesh", "Mesh has no faces; it will import as nothing."))
            continue
        if triangles > settings.triangle_limit:
            report.issues.append(Issue(ERROR, obj.name, "too_many_triangles",
                                       f"{triangles:,} triangles; Roblox's limit is {settings.triangle_limit:,} per mesh. "
                                       "Decimate it or split it into several objects."))
        if any(s < 0 for s in obj.scale):
            report.issues.append(Issue(ERROR, obj.name, "negative_scale",
                                       "Negative scale (mirrored). Normals will be inside-out in Roblox. Apply the transform.",
                                       fixable=True))
        elif any(abs(s - 1.0) > 1e-4 for s in obj.scale):
            sx, sy, sz = obj.scale
            report.issues.append(Issue(WARNING, obj.name, "unapplied_scale",
                                       f"Scale is ({sx:.3g}, {sy:.3g}, {sz:.3g}). Apply it so Roblox gets the real size "
                                       "and collisions/UVs behave.", fixable=True))
        if non_manifold:
            report.issues.append(Issue(WARNING, obj.name, "not_watertight",
                                       f"{non_manifold} open/non-manifold edge(s). Roblox wants watertight meshes; "
                                       "holes can show backfaces and break collisions."))
        if ngons:
            report.issues.append(Issue(INFO, obj.name, "ngons",
                                       f"{ngons} n-gon(s). They'll be triangulated on export; quads usually shade better."))
        if min(dims) < settings.min_thickness:
            report.issues.append(Issue(WARNING, obj.name, "zero_thickness",
                                       "Flat (zero thickness). Roblox meshes need some volume; add a Solidify modifier."))
        mats = [s.material for s in obj.material_slots if s.material]
        if len(mats) > 1:
            report.issues.append(Issue(INFO, obj.name, "multiple_materials",
                                       f"{len(mats)} materials: Roblox will split this into {len(mats)} MeshParts."))
        if any(material_needs_uvs(m) for m in mats) and not obj.data.uv_layers:
            report.issues.append(Issue(ERROR, obj.name, "missing_uvs",
                                       "Uses an image texture but has no UV map; the texture won't show. Unwrap it (U)."))
        for img in sorted({name for m in mats for name in missing_images(m)}):
            report.issues.append(Issue(ERROR, obj.name, "missing_texture",
                                       f"Texture image '{img}' can't be found on disk, so it won't be embedded."))
        if PIVOT_NAME_PATTERN.search(obj.name):
            center_local = sum((Vector(c) for c in obj.bound_box), Vector()) / 8
            size = max(dims.length, 1e-6)
            offset = (obj.matrix_world.to_3x3() @ center_local).length
            if offset > settings.pivot_tolerance * size:
                report.issues.append(Issue(WARNING, obj.name, "pivot_off_center",
                                           f"Pivot is {offset:.3g} studs from the centre. Wheels, doors and rotors spin "
                                           "around the pivot in Roblox; centre it.", fixable=True))
        if DEFAULT_NAME_PATTERN.match(obj.name):
            report.issues.append(Issue(INFO, obj.name, "default_name",
                                       "Default Blender name. A real name makes the Roblox model much easier to script."))

        if settings.check_floating_islands:
            islands = island_boxes(obj, depsgraph)
            if len(islands) > 1:
                groups = connected_groups(islands, settings.gap_tolerance)
                if len(groups) > 1:
                    loose = sum(len(g) for g in groups[1:])
                    report.issues.append(Issue(WARNING, obj.name, "floating_piece",
                                               f"{loose} piece(s) of this mesh don't touch the rest (gap > "
                                               f"{settings.gap_tolerance} studs). Check for floating geometry."))

    if settings.check_floating_objects and len(meshes) > 1:
        groups = connected_groups(boxes, settings.gap_tolerance)
        if len(groups) > 1:
            main = set(groups[0])
            for group in groups[1:]:
                for i in group:
                    gap = min(box_gap(boxes[i], boxes[j]) for j in main)
                    report.issues.append(Issue(ERROR, meshes[i].name, "floating_object",
                                               f"Doesn't touch the main model (gap {gap:.3g} studs). Move it so it's "
                                               "attached, or export it separately."))
    return report
