"""Headless tests for Roblox Export Kit.

Run with Blender's Python module:   pip install bpy  &&  python -m unittest discover -s tests -v
or inside Blender:                  blender -b --python-expr "import runpy; runpy.run_path('tests/test_addon.py')"
"""
import json
import math
import os
import sys
import tempfile
import unittest

import bpy
from mathutils import Vector

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import roblox_export_kit  # noqa: E402
from roblox_export_kit import checks, exporter, fixes  # noqa: E402

_registered = False


def setUpModule():
    global _registered
    if not _registered:
        roblox_export_kit.register()
        _registered = True


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not hasattr(bpy.types.Scene, "roblox_export_kit"):
        roblox_export_kit.register()


def cube(name, location=(0, 0, 0), scale=(1, 1, 1), size=2.0):
    bpy.ops.mesh.primitive_cube_add(size=size, location=location)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = scale
    return obj


def wheel(name, location):
    bpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=0.3, location=location, rotation=(math.pi / 2, 0, 0))
    obj = bpy.context.active_object
    obj.name = name
    return obj


def world_box(obj):
    bpy.context.view_layer.update()
    return checks.world_bounds(obj)


def codes(report, name=None):
    return {i.code for i in report.issues if name is None or i.object_name == name}


def build_car():
    """A small car: body (unapplied scale) + 4 wheels touching it."""
    body = cube("Body", location=(0, 0, 1), scale=(2, 1, 0.5))  # 4 x 2 x 1 studs
    wheels = [wheel(f"Wheel_{n}", loc) for n, loc in
              [("FL", (1.4, 1.15, 0.5)), ("FR", (1.4, -1.15, 0.5)), ("RL", (-1.4, 1.15, 0.5)), ("RR", (-1.4, -1.15, 0.5))]]
    bpy.context.view_layer.update()
    return body, wheels


class CheckTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_clean_car_has_only_scale_warning(self):
        body, wheels = build_car()
        report = checks.run_checks([body, *wheels])
        self.assertEqual(report.errors, [], [i.message for i in report.errors])
        self.assertEqual(codes(report, "Body"), {"unapplied_scale"})
        self.assertEqual(len(report.objects), 5)
        # body is 4 x 2 x 1 Blender units -> Roblox X=4, Y(up)=1, Z=2
        body_info = next(o for o in report.objects if o["name"] == "Body")
        self.assertEqual(body_info["size_studs"], [4.0, 1.0, 2.0])

    def test_floating_object_detected(self):
        body, wheels = build_car()
        spoiler = cube("Spoiler", location=(0, 0, 5), scale=(1, 0.2, 0.1))
        report = checks.run_checks([body, *wheels, spoiler])
        floating = [i for i in report.errors if i.code == "floating_object"]
        self.assertEqual([i.object_name for i in floating], ["Spoiler"])
        self.assertIn("gap", floating[0].message)

    def test_floating_piece_inside_one_mesh(self):
        a = cube("Crate")
        b = cube("Loose", location=(10, 0, 0))
        bpy.ops.object.select_all(action="DESELECT")
        a.select_set(True)
        b.select_set(True)
        bpy.context.view_layer.objects.active = a
        bpy.ops.object.join()
        report = checks.run_checks([a])
        self.assertIn("floating_piece", codes(report, "Crate"))

    def test_triangle_limit_and_ngons(self):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=180, ring_count=90)
        dense = bpy.context.active_object
        dense.name = "DenseRock"
        report = checks.run_checks([dense])
        self.assertIn("too_many_triangles", codes(report, "DenseRock"))
        self.assertGreater(report.total_triangles, checks.ROBLOX_TRIANGLE_LIMIT)
        bpy.ops.mesh.primitive_cylinder_add(vertices=12)
        cyl = bpy.context.active_object
        cyl.name = "Barrel"
        self.assertIn("ngons", codes(checks.run_checks([cyl]), "Barrel"))

    def test_negative_scale_flat_open_and_defaults(self):
        mirrored = cube("Mirror", scale=(-1, 1, 1))
        bpy.ops.mesh.primitive_plane_add(location=(5, 0, 0))
        plane = bpy.context.active_object
        report = checks.run_checks([mirrored, plane], checks.Settings(check_floating_objects=False))
        self.assertIn("negative_scale", codes(report, "Mirror"))
        self.assertIn("zero_thickness", codes(report, "Plane"))
        self.assertIn("not_watertight", codes(report, "Plane"))
        self.assertIn("default_name", codes(report, "Plane"))

    def test_missing_uvs_with_texture(self):
        obj = cube("Sign")
        obj.data.uv_layers.remove(obj.data.uv_layers[0])
        mat = bpy.data.materials.new("SignMat")
        if bpy.app.version < (5, 0, 0):
            mat.use_nodes = True
        tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.new("SignImage", 8, 8)
        obj.data.materials.append(mat)
        self.assertIn("missing_uvs", codes(checks.run_checks([obj]), "Sign"))

    def test_multiple_materials_info(self):
        obj = cube("TwoTone")
        obj.data.materials.append(bpy.data.materials.new("A"))
        obj.data.materials.append(bpy.data.materials.new("B"))
        self.assertIn("multiple_materials", codes(checks.run_checks([obj]), "TwoTone"))

    def test_wheel_pivot_off_center(self):
        w = wheel("Wheel_Test", (0, 0, 0))
        w.data.transform(__import__("mathutils").Matrix.Translation((0.8, 0, 0)))
        self.assertIn("pivot_off_center", codes(checks.run_checks([w]), "Wheel_Test"))

    def test_scene_unit_scale_warning(self):
        bpy.context.scene.unit_settings.scale_length = 0.01
        self.assertIn("unit_scale", codes(checks.run_checks([cube("Box")])))


class FixTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_apply_rotation_scale_keeps_world_shape_and_children(self):
        parent = cube("Base", location=(1, 2, 3), scale=(2, -1, 0.5))
        parent.rotation_euler = (0.3, 0.2, 0.9)
        child = cube("Antenna", location=(1, 2, 5), scale=(0.1, 0.1, 1))
        child.parent = parent
        child.matrix_parent_inverse = parent.matrix_world.inverted()
        bpy.context.view_layer.update()
        before_parent = world_box(parent)
        before_child = child.matrix_world.translation.copy()
        normals_out = checks.evaluated_mesh_stats  # noqa: F841  (just to show stats still work afterwards)

        fixed = fixes.apply_rotation_scale([parent])
        self.assertEqual(fixed, ["Base"])
        bpy.context.view_layer.update()
        after = world_box(parent)
        for i in range(2):
            self.assertTrue((before_parent[i] - after[i]).length < 1e-4)
        self.assertTrue((child.matrix_world.translation - before_child).length < 1e-4)
        self.assertEqual(tuple(round(s, 6) for s in parent.scale), (1.0, 1.0, 1.0))
        # normals point outwards again after the mirror was baked in
        mesh = parent.data
        center = sum((v.co for v in mesh.vertices), Vector()) / len(mesh.vertices)
        for poly in mesh.polygons:
            self.assertGreater((poly.center - center).dot(poly.normal), 0)
        self.assertNotIn("negative_scale", codes(checks.run_checks([parent])))

    def test_center_pivots(self):
        w = wheel("Wheel_X", (0, 0, 0))
        w.data.transform(__import__("mathutils").Matrix.Translation((0.8, 0, 0)))
        bpy.context.view_layer.update()
        before = world_box(w)
        self.assertEqual(fixes.center_pivots([w]), ["Wheel_X"])
        bpy.context.view_layer.update()
        after = world_box(w)
        self.assertTrue((before[0] - after[0]).length < 1e-5)
        self.assertAlmostEqual(w.matrix_world.translation.x, 0.8, places=5)
        self.assertNotIn("pivot_off_center", codes(checks.run_checks([w])))

    def test_operators_run(self):
        body, wheels = build_car()
        for o in [body, *wheels]:
            o.select_set(True)
        self.assertEqual(bpy.ops.roblox_export_kit.check(), {"FINISHED"})
        s = bpy.context.scene.roblox_export_kit
        self.assertIn("unapplied_scale", [i.code for i in s.issues])
        self.assertEqual(bpy.ops.roblox_export_kit.apply_transforms(), {"FINISHED"})
        self.assertNotIn("unapplied_scale", [i.code for i in s.issues])


class ExportTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.tmp = tempfile.mkdtemp()

    def _reimport(self, path):
        reset()
        if path.endswith(".fbx"):
            bpy.ops.import_scene.fbx(filepath=path, axis_forward="Z", axis_up="Y")
        else:
            bpy.ops.import_scene.gltf(filepath=path)
        bpy.context.view_layer.update()
        return {o.name: o for o in bpy.data.objects if o.type == "MESH"}

    def _check_roundtrip(self, fmt):
        body, wheels = build_car()
        fixes.apply_rotation_scale([body])
        result = exporter.export_objects([body, *wheels], self.tmp, "Car", fmt=fmt)
        path = result["files"][0]
        self.assertTrue(os.path.getsize(path) > 0)
        imported = self._reimport(path)
        self.assertEqual(set(imported), {"Body", "Wheel_FL", "Wheel_FR", "Wheel_RL", "Wheel_RR"})
        lo, hi = checks.world_bounds(imported["Body"])
        dims = hi - lo
        for got, want in zip(dims, (4.0, 2.0, 1.0)):
            self.assertAlmostEqual(got, want, places=3)
        self.assertAlmostEqual((lo + hi).z / 2, 1.0, places=3)  # still 1 unit off the ground
        return result

    def test_fbx_roundtrip_scale_and_axes(self):
        result = self._check_roundtrip("FBX")
        with open(result["manifest"]) as fh:
            manifest = json.load(fh)
        self.assertEqual(manifest["format"], "FBX")
        self.assertEqual(len(manifest["objects"]), 5)
        self.assertEqual(manifest["total_triangles"], result["total_triangles"])

    def test_glb_roundtrip(self):
        self._check_roundtrip("GLB")

    def test_errors_block_export_unless_allowed(self):
        body, wheels = build_car()
        floating = cube("Floating", location=(0, 0, 20))
        with self.assertRaises(RuntimeError) as cm:
            exporter.export_objects([body, *wheels, floating], self.tmp, "Blocked")
        self.assertIn("Floating", str(cm.exception))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "Blocked.fbx")))
        result = exporter.export_objects([body, *wheels, floating], self.tmp, "Forced", allow_errors=True)
        self.assertTrue(os.path.exists(result["files"][0]))

    def test_per_object_mode_and_children(self):
        a = cube("Crate_A")
        b = cube("Crate_B", location=(5, 0, 0))
        lid = cube("Crate_B_Lid", location=(5, 0, 1.2), scale=(1, 1, 0.1))
        lid.parent = b
        lid.matrix_parent_inverse = b.matrix_world.inverted()
        settings = checks.Settings(check_floating_objects=False)
        result = exporter.export_objects([a, b], self.tmp, "Pack", mode="PER_OBJECT", settings=settings,
                                         allow_errors=True)
        names = sorted(os.path.basename(f) for f in result["files"])
        self.assertEqual(names, ["Crate_A.fbx", "Crate_B.fbx"])
        imported = self._reimport(os.path.join(self.tmp, "Crate_B.fbx"))
        self.assertEqual(set(imported), {"Crate_B", "Crate_B_Lid"})


if __name__ == "__main__":
    unittest.main()
