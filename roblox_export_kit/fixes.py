"""One-click fixes. They edit mesh data directly (no bpy.ops), so they work from scripts and in
background mode, and children keep their world positions."""
from __future__ import annotations

from typing import Iterable, List

import bpy
from mathutils import Matrix, Vector


def _compensate_children(obj: bpy.types.Object, change: Matrix) -> None:
    """obj's world matrix was multiplied on the right by change^-1; keep children where they were."""
    for child in obj.children:
        child.matrix_parent_inverse = change @ child.matrix_parent_inverse


def _single_user_mesh(obj: bpy.types.Object) -> None:
    if obj.data.users > 1:
        obj.data = obj.data.copy()


def apply_rotation_scale(objects: Iterable[bpy.types.Object]) -> List[str]:
    """Bake rotation and scale into the mesh so the object has rotation 0 and scale 1.
    Negative scale is handled too (normals are flipped back so they face outwards)."""
    fixed = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        loc, rot, scale = obj.matrix_basis.decompose()
        if rot == rot.__class__() and all(abs(s - 1) < 1e-6 for s in scale):
            continue
        _single_user_mesh(obj)
        m = rot.to_matrix().to_4x4() @ Matrix.Diagonal(scale.to_4d())
        obj.data.transform(m)
        if m.determinant() < 0:
            obj.data.flip_normals()
        obj.data.update()
        obj.matrix_basis = Matrix.Translation(loc)
        _compensate_children(obj, m)
        fixed.append(obj.name)
    return fixed


def center_pivots(objects: Iterable[bpy.types.Object]) -> List[str]:
    """Move each object's origin to the centre of its bounding box without moving the mesh."""
    fixed = []
    for obj in objects:
        if obj.type != "MESH" or not obj.data.vertices:
            continue
        center = sum((Vector(c) for c in obj.bound_box), Vector()) / 8
        if center.length < 1e-6:
            continue
        _single_user_mesh(obj)
        shift = Matrix.Translation(center)
        obj.data.transform(Matrix.Translation(-center))
        obj.data.update()
        obj.matrix_world = obj.matrix_world @ shift
        _compensate_children(obj, Matrix.Translation(-center))
        fixed.append(obj.name)
    return fixed
