# Roblox Export Kit (Blender add-on)

**Check your model against Roblox's rules and export it in one click: right scale, right axes, one combined file.**

Getting a Blender model into Roblox usually goes wrong in the same few ways: it imports 100× too big or lying on its side, a wheel spins around the wrong point, a part is floating a few centimetres off the body, a mesh is over the triangle limit, or the texture is missing. This add-on catches those **before** you import, fixes the common ones for you, and exports with [Roblox's recommended settings](https://create.roblox.com/docs/art/blender#export-settings).

Sidebar (**N**) → **Roblox** tab:

```
1. Check   →  list of problems, click one to select the object
2. Fix     →  Apply Rotation & Scale · Centre Pivots
3. Export  →  one combined .fbx (or .glb) + a manifest.json
```

## What it checks

| | Check | Why |
|---|---|---|
| ❌ | **Over 20,000 triangles** per mesh | Roblox's [per-mesh limit](https://create.roblox.com/docs/art/modeling/specifications) |
| ❌ | **Floating objects**: parts that don't touch the rest of the model | Floating trims, badly joined parts |
| ❌ | **Negative scale** (mirrored) | Normals end up inside-out in Roblox |
| ❌ | **Image texture but no UV map** | Texture won't show |
| ❌ | **Texture file missing on disk** | Can't be embedded |
| ⚠️ | **Unapplied scale** | Wrong size, odd collisions |
| ⚠️ | **Loose pieces inside one mesh** that don't touch the rest | Floating geometry hidden in a joined mesh |
| ⚠️ | **Not watertight** (open / non-manifold edges) | Roblox wants watertight meshes; holes show backfaces |
| ⚠️ | **Zero thickness** | Roblox meshes need volume |
| ⚠️ | **Wheel / door / rotor pivot off-centre** (by name) | They rotate around the pivot in Roblox |
| ⚠️ | Scene **Unit Scale ≠ 1** | Breaks the recommended FBX scale setup |
| ⚠️ | Duplicate object names | Hard to script in Roblox |
| ℹ️ | N-gons, multiple materials (= several MeshParts), default names like `Cube.003` | Good to know |

Checks run on the mesh **as it will export** (modifiers applied). Errors block export unless you tick *Export even with errors*.

## Fixes

- **Apply Rotation & Scale**: bakes them into the mesh, flips normals back after negative scale, keeps children exactly where they were.
- **Centre Pivots**: moves the origin to the centre of each wheel/door/rotor (or every selected object) without moving the mesh.

Both are undoable.

## Export

- **One combined file** (default) so the whole model is one import in Studio, or **one file per object** for asset packs
- **FBX** with Roblox's settings: *Apply Scalings = FBX Unit Scale*, *Forward = Z*, *Up = Y*, *Path Mode = Copy* + *Embed Textures*, no leaf bones, animation only if you ask for it
- **glTF (.glb)** also supported
- A **`.manifest.json`** next to the file: every object's triangle count, size in studs (Roblox X/Y/Z), pivot, materials, and any warnings. Handy for pipelines and for checking the import in Studio

In Studio's 3D Importer the model then comes in at **1 Blender unit = 1 stud** with the same orientation.

## Install

1. Download [`roblox_export_kit.zip`](roblox_export_kit.zip) (don't unzip it).
2. Blender 4.2+: **Edit → Preferences → Get Extensions → ⌄ (top right) → Install from Disk…** and pick the zip.
   Blender 3.6–4.1: **Edit → Preferences → Add-ons → Install…** and pick the zip.
3. Press **N** in the 3D Viewport and open the **Roblox** tab.

## Use it from scripts

```python
from roblox_export_kit import checks, exporter, fixes  # (bl_ext.user_default.roblox_export_kit on 4.2+)

objs = bpy.context.selected_objects
print(checks.run_checks(objs).summary())
fixes.apply_rotation_scale(objs)
exporter.export_objects(objs, "/path/to/out", "MyCar", fmt="FBX", mode="COMBINED")
```

## Tests

The tests run headlessly with Blender's Python module. They build a small car with planted problems, check that every problem is found, run the fixes and verify the world-space shape didn't move, then **export, re-import and confirm the size and orientation survive the round trip** (FBX and GLB).

```bash
pip install bpy          # Blender as a Python module (needs the matching Python version)
python -m unittest discover -s tests -v
```

## License

MIT © QuartzGamesStudios. Not affiliated with Roblox Corporation or the Blender Foundation.
