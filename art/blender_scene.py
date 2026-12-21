"""Build a portable Time Trails project in Blender 5.3.

blender --background --factory-startup --python-exit-code 1 --python art/blender_scene.py -- FOLDER
"""

import json
import os
from pathlib import Path
import sys

import math
import numpy as np
import bpy
from mathutils import Euler, Vector

PIXELS = 100.0
LAYERS = "01 · Motion in time"
REFERENCE = "02 · Exact composite"


def media(path):
    """Resolve only relative paths inside the folder that travels with the blend."""
    file = Path(path).resolve(strict=True)
    return str(file), "//" + file.relative_to(Path.cwd()).as_posix()


def configure(scene, spec, folder):
    render = scene.render
    render.engine = "BLENDER_EEVEE"
    render.resolution_x = spec["width"]
    render.resolution_y = spec["height"]
    render.resolution_percentage = 100
    render.pixel_aspect_x = render.pixel_aspect_y = 1
    render.fps = max(1, round(spec["fps"]))
    render.fps_base = render.fps / spec["fps"]
    render.film_transparent = True
    render.image_settings.file_format = "PNG"
    render.image_settings.color_mode = "RGBA"
    render.image_settings.color_depth = "8"
    render.filepath = f"//renders/{folder}/frame-"
    render.dither_intensity = 0
    render.filter_size = 0.01
    scene.eevee.taa_render_samples = 1
    scene.eevee.taa_samples = 1
    scene.eevee.use_taa_reprojection = False
    scene.eevee.use_shadows = False
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.frame_start = 1
    scene.frame_end = spec["count"]
    scene.sync_mode = "FRAME_DROP"

    lens = bpy.data.cameras.new(f"Frame · {folder}")
    lens.type = "ORTHO"
    lens.sensor_fit = "HORIZONTAL"  # Also fixes the width on portrait captures.
    lens.ortho_scale = spec["width"] / PIXELS
    lens.clip_end = 200
    lens.passepartout_alpha = 1
    camera = bpy.data.objects.new(lens.name, lens)
    scene.collection.objects.link(camera)
    camera.location.z = 125
    camera.hide_select = True
    scene.camera = camera

    if spec.get("audio"):
        file, relative = media(spec["audio"])
        strips = scene.sequence_editor_create().strips
        strip = strips.new_sound("Original audio", file, 1, 1)
        strip.sound.filepath = relative
        scene.sync_mode = "AUDIO_SYNC"
        # Camera pictures stay independent of the sound-only sequencer.
        render.use_sequencer = False


def collection(parent, name):
    result = bpy.data.collections.new(name)
    parent.children.link(result)
    return result


def link(group, name, data):
    obj = bpy.data.objects.new(name, data)
    group.objects.link(obj)
    return obj


def linear(owner, mode="LINEAR"):
    animation = owner.animation_data
    if not animation or not animation.action:
        return
    strip = animation.action.layers[0].strips[0]
    for curve in strip.channelbag(animation.action_slot).fcurves:
        for point in curve.keyframe_points:
            point.interpolation = mode


def material(name, path, count, owner=None, exposure=None):
    file, relative = media(path)
    image = bpy.data.images.load(file, check_existing=False)
    image.name = name
    image.source = "SEQUENCE"
    image.filepath_raw = relative
    image.colorspace_settings.name = "sRGB"
    image.alpha_mode = "NONE"
    mat = bpy.data.materials.new(name)
    tree = mat.node_tree
    tree.nodes.clear()

    def node(kind, x, y):
        item = tree.nodes.new("ShaderNode" + kind)
        item.location = (x, y)
        return item

    texture = node("TexImage", -960, 0)
    texture.image = image
    texture.extension = "EXTEND"
    texture.interpolation = "Linear" if owner else "Closest"
    user = texture.image_user
    user.frame_start = 1
    user.frame_duration = count
    user.use_auto_refresh = True
    user.use_cyclic = False
    wire = tree.links.new
    color = texture.outputs["Color"]
    if owner:
        # Diffuse falloff at the silhouette keeps the relief legible as the camera orbits.
        geom = node("NewGeometry", -950, -420)
        dot = node("VectorMath", -750, -420)
        dot.operation = "DOT_PRODUCT"
        wire(geom.outputs["Normal"], dot.inputs[0])
        dot.inputs[1].default_value = (-0.35, 0.69, 0.63)
        light = node("Math", -530, -420)
        light.operation = "MULTIPLY_ADD"
        wire(dot.outputs["Value"], light.inputs[0])
        light.inputs[1].default_value = 0.36
        light.inputs[2].default_value = 0.80
        if exposure["palette"]:
            gray = node("RGBToBW", -670, 300)
            wire(color, gray.inputs[0])
            ramp = node("ValToRGB", -450, 320)
            wire(gray.outputs[0], ramp.inputs[0])
            elements = ramp.color_ramp.elements
            elements.new(0.342)
            for stop, rgb in zip(elements, exposure["palette"]):
                stop.color = (*(pow(channel / 255, 2.2) for channel in rgb), 1)
            dye = node("MixRGB", -100, 200)
            dye.inputs[0].default_value = exposure["mix"]
            wire(color, dye.inputs[1])
            wire(ramp.outputs[0], dye.inputs[2])
            color = dye.outputs[0]
    emission = node("Emission", 140, 0)
    wire(color, emission.inputs[0])
    output = emission
    if owner:
        wire(light.outputs[0], emission.inputs[1])
        mat.surface_render_method = "BLENDED"
        mat.use_backface_culling = True
        mat.use_transparency_overlap = False
        clear = node("BsdfTransparent", 140, 190)
        output = node("MixShader", 355, 100)
        wire(clear.outputs[0], output.inputs[1])
        wire(emission.outputs[0], output.inputs[2])
        owner["Opacity"] = float(exposure["opacity"])
        owner.id_properties_ui("Opacity").update(
            min=0.0, max=1.0, subtype="FACTOR", default=1.0
        )
        driver = output.inputs[0].driver_add("default_value").driver
        driver.type = "AVERAGE"
        target = driver.variables.new().targets[0]
        target.id = owner
        target.data_path = '["Opacity"]'
    target = node("OutputMaterial", 560, 0)
    wire(output.outputs[0], target.inputs["Surface"])
    tree.nodes.active = texture
    return mat, user


def screen(group, spec, name, path):
    x = spec["width"] / (2 * PIXELS)
    y = spec["height"] / (2 * PIXELS)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        [(-x, -y, 0), (x, -y, 0), (x, y, 0), (-x, y, 0)], [], [(0, 1, 2, 3)]
    )
    uv = mesh.uv_layers.new()
    for loop, point in zip(uv.data, [(0, 0), (1, 0), (1, 1), (0, 1)]):
        loop.uv = point
    mesh.update()
    mesh.materials.append(material(name, path, spec["count"])[0])
    return link(group, name, mesh)


def rig(scene, spec):
    view = spec["camera"]
    camera = scene.camera
    camera.name = "Orbit · time axis Z"
    camera.data.ortho_scale = spec["width"] / PIXELS / view["zoom"]
    length = max(spec["width"], spec["height"]) / PIXELS
    radius = length * 10
    camera.data.clip_end = radius * 3
    camera.hide_select = False
    for f in (range(spec["count"]) if view["sweep"] else (0,)):
        t = f / max(1, spec["count"] - 1)
        yaw = view["yaw"] + view["sweep"] * t * t * (3 - 2 * t)
        camera.rotation_euler = Euler(
            (-math.radians(view["pitch"]), math.radians(yaw), 0), "XYZ"
        )
        camera.location = camera.rotation_euler.to_matrix() @ Vector((0, 0, radius))
        if view["sweep"]:
            camera.keyframe_insert("rotation_euler", frame=f + 1)
            camera.keyframe_insert("location", frame=f + 1)
    linear(camera)
    stage = collection(scene.collection, "00 · Moving backdrop")
    back = screen(stage, spec, "Background video", spec["background"])
    back.parent = camera
    back.location.z = -radius * 1.82
    back.scale = (1 / view["zoom"], 1 / view["zoom"], 1)
    back.hide_select = True
    stage.hide_render = stage.hide_viewport = not view["backdrop"]
    scene.render.film_transparent = True


def shell(name, path):
    with np.load(path, allow_pickle=False) as source:
        vertices = source["vertices"]
        faces = source["triangles"].astype(np.int32)
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(vertices))
    mesh.vertices.foreach_set("co", (vertices[:, :3] / PIXELS).ravel())
    mesh.loops.add(faces.size)
    mesh.loops.foreach_set("vertex_index", faces.ravel())
    mesh.polygons.add(len(faces))
    mesh.polygons.foreach_set("loop_start", np.arange(0, faces.size, 3, dtype=np.int32))
    mesh.polygons.foreach_set("use_smooth", np.ones(len(faces), bool))
    mesh.update(calc_edges=True)
    uv = mesh.uv_layers.new()
    uv.data.foreach_set("uv", vertices[faces.ravel(), 3:].ravel())
    mesh.update()
    return mesh


def library(group, track, title, meshes):
    """A single, script-free selector per take. The source objects remain editable."""
    tree = bpy.data.node_groups.new(title + " · sampled poses", "GeometryNodeTree")
    tree.interface.new_socket(
        name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
    )
    slot = tree.interface.new_socket(
        name="Delay (frames)", in_out="INPUT", socket_type="NodeSocketInt"
    )
    slot.min_value = 0
    slot.max_value = 48 * 48
    matte = tree.interface.new_socket(
        name="Surface", in_out="INPUT", socket_type="NodeSocketMaterial"
    )
    nodes = tree.nodes
    wire = tree.links.new
    inp = nodes.new("NodeGroupInput")
    out = nodes.new("NodeGroupOutput")
    inp.location = (-780, 180)
    out.location = (375, 0)
    pick = nodes.new("GeometryNodeIndexSwitch")
    pick.data_type = "GEOMETRY"
    pick.location = (-200, 0)
    while len(pick.index_switch_items) < track["length"] + 1:
        pick.index_switch_items.new()
    # Sample the same retimed source index as the texture. Scene Time is an
    # explicit dependency, so a random seek also updates the topology immediately.
    clock = nodes.new("GeometryNodeInputSceneTime")
    clock.location = (-1670, 770)

    def schedule(x, label, values):
        table = nodes.new("GeometryNodeIndexSwitch")
        table.data_type = "INT"
        table.location = (x, 580)
        table.label = label
        while len(table.index_switch_items) < len(values) + 1:
            table.index_switch_items.new()
        for frame, val in enumerate(values, 2):
            table.inputs[frame].default_value = val
        wire(clock.outputs["Frame"], table.inputs[0])
        return table.outputs[0]

    layers = track["exposures"]
    indices = layers[0]["frames"]
    now = schedule(-1110, "Retimed capture", [f[0] + 1 if f else 0 for f in indices])
    available = schedule(
        -1390,
        "History since cut",
        [
            max((e["lag"] for e in layers if e["frames"][i]), default=0)
            for i in range(len(indices))
        ],
    )
    delay = inp.outputs["Delay (frames)"]
    offset = nodes.new("FunctionNodeIntegerMath")
    offset.operation = "SUBTRACT"
    offset.location = (-540, 510)
    wire(now, offset.inputs[0])
    wire(delay, offset.inputs[1])
    valid = nodes.new("FunctionNodeCompare")
    valid.data_type = "INT"
    valid.operation = "GREATER_EQUAL"
    valid.location = (-520, 780)
    wire(available, valid.inputs["A"])
    wire(delay, valid.inputs["B"])
    visible = nodes.new("GeometryNodeSwitch")
    visible.input_type = "INT"
    visible.location = (-270, 520)
    wire(valid.outputs[0], visible.inputs["Switch"])
    wire(offset.outputs[0], visible.inputs["True"])
    wire(visible.outputs[0], pick.inputs[0])

    # Index zero is empty. Gaps in the mask stay empty, including at cuts.
    for idx in sorted(map(int, track["origins"])):
        name = f"{title} · capture {idx+1:03d}"
        key = (track["folder"], idx)
        if key not in meshes:
            mesh = shell(name, Path(track["folder"]) / f"{idx+1:06d}.npz")
            item = link(group, name, mesh)
            item.location.z = idx * 1.5
            meshes[key] = item
        item = meshes[key]
        src = nodes.new("GeometryNodeObjectInfo")
        src.transform_space = "ORIGINAL"
        src.inputs["Object"].default_value = item
        src.hide = True
        src.location = (-520, -60 - idx * 32)
        src.label = f"Frame {idx+1}"
        wire(src.outputs["Geometry"], pick.inputs[idx + 2])
    use = nodes.new("GeometryNodeSetMaterial")
    use.location = (90, 0)
    wire(pick.outputs[0], use.inputs["Geometry"])
    wire(inp.outputs["Surface"], use.inputs["Material"])
    wire(use.outputs["Geometry"], out.inputs["Geometry"])
    return tree, slot.identifier, matte.identifier


def transform(spec, track, frame):
    idx, z, registration = frame
    sx, sy = track["origins"][str(idx)]
    a, b, x, c, d, y = registration or track["pose"]
    x = (a * sx + b * sy + x - spec["width"] * 0.5) / PIXELS
    y = (spec["height"] * 0.5 - c * sx - d * sy - y) / PIXELS
    view = spec["camera"]
    z = (z * view["depth"] + track["z"] * max(spec["width"], spec["height"])) / PIXELS
    length = math.hypot(a, c)
    scale = (
        length,
        math.copysign(math.hypot(b, d), a * d - b * c),
        length * view["thickness"],
    )
    return Vector((x, y, z)), math.atan2(-c, a), scale


def exposure(spec, track, sample, title, group, control, selector):
    obj = link(group, title, bpy.data.meshes.new(title))
    obj.parent = control
    obj["Delay in source frames"] = sample["lag"]
    obj.show_name = False
    tree, slot, matte = selector
    mod = obj.modifiers.new("Pose at this instant", "NODES")
    mod.node_group = tree
    inputs = getattr(getattr(mod, "properties", None), "inputs", None)
    first = min(map(int, track["origins"]), default=None)
    user = None
    if first is not None:
        path = Path(track["folder"]) / f"{first+1:06d}.jpg"
        mat, user = material(title, path, spec["count"], obj, sample)
        if inputs is not None:
            inputs[matte]["value"] = mat
        else:
            mod[matte] = mat
        obj.data.materials.append(mat)
    if inputs is not None:
        inputs[slot]["value"] = sample["lag"]
    else:
        mod[slot] = sample["lag"]
    positions = []
    for frame, entry in enumerate(sample["frames"], 1):
        valid = entry and str(entry[0]) in track["origins"]
        src = entry[0] + 1 if valid else 0
        if user:
            user.frame_offset = (src or first + 1) - frame
            user.keyframe_insert("frame_offset", frame=frame)
        if not valid:
            positions.append(None)
            continue
        pos, angle, scale = transform(spec, track, entry)
        obj.location = pos - control.location
        obj.rotation_euler.z = angle
        obj.scale = scale
        positions.append(tuple(obj.location))
        obj.keyframe_insert("location", frame=frame, group="Motion · XYZ")
        if track["settings"].get("stabilize"):
            obj.keyframe_insert("rotation_euler", frame=frame, group="Registration")
            obj.keyframe_insert("scale", frame=frame, group="Registration")
    linear(obj)
    if user:
        linear(mat.node_tree, "CONSTANT")
    return obj, positions


def trail_curve(group, name, points, control, visible, width):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = width / PIXELS * 0.00085
    curve.bevel_resolution = 2
    line = None
    last = None
    for p in points:
        if p is None:
            line = None
            continue
        if line is None:
            line = curve.splines.new("POLY")
        elif p == last:
            continue
        else:
            line.points.add(1)
        line.points[-1].co = (*p, 1)
        last = p
    mat = bpy.data.materials.new(name)
    tree = mat.node_tree
    tree.nodes.clear()
    glow = tree.nodes.new("ShaderNodeEmission")
    glow.inputs["Color"].default_value = (0.42, 0.93, 0.85, 1)
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(glow.outputs[0], output.inputs["Surface"])
    curve.materials.append(mat)
    path = link(group, name, curve)
    path.parent = control
    path.hide_render = path.hide_viewport = not visible
    return path


def isolations(scene, groups):
    scene.view_layers[0].name = "All · motion"
    # Render only the master by default. Large projects still have a separate
    # collection per shutter without multiplying hundreds of dependency graphs.
    if len(groups) > 32:
        return
    for group, parent, _, _ in groups:
        layer = scene.view_layers.new(group.name)
        layer.use = False
        for branch in layer.layer_collection.children:
            if branch.collection != parent:
                branch.exclude = True
                continue
            for child in branch.children:
                child.exclude = child.collection != group


def layout(scene, selected):
    bpy.context.window.scene = scene
    bpy.context.window.view_layer = scene.view_layers[0]
    bpy.context.view_layer.update()
    if selected:
        selected.select_set(True)
        bpy.context.view_layer.objects.active = selected
    for area in bpy.context.screen.areas:
        space = area.spaces.active
        if area.type == "VIEW_3D":
            space.region_3d.view_perspective = "CAMERA"
            space.region_3d.view_camera_zoom = 8
            space.region_3d.view_distance = 14
            space.overlay.show_overlays = False
            space.shading.type = "MATERIAL"
            space.shading.use_scene_world = True
        elif area.type == "PROPERTIES" and selected:
            space.context = "OBJECT"
        elif area.type == "OUTLINER":
            space.show_restrict_column_viewport = True
            space.show_restrict_column_render = True


NOTES = """TIME TRAILS     /     MOTION IN TIME

01 · Motion in time
Space plays the timeline. Middle-drag to orbit outside the camera, Numpad 0
to return. X and Y follow the recorded silhouette. Z is playback time.
Every exposure has a mesh, an Outliner collection, XYZ animation, a material,
an opacity slider in Object Properties and a Geometry Nodes frame selector.
Use Delta Transform on an Echo to offset all its keys. To retime a pose,
match the Geometry Nodes delay and its animated texture frame offsets.
Scale the Move control on Z to stretch a subject's history. Show its Path
collection object to reveal the center trajectory. Hide the moving backdrop
to orbit clear of the footage. A camera sweep uses editable XYZ and rotation keys.
For up to 32 exposures, the View Layer menu isolates each one. Only All renders
by default. Use the Outliner camera and monitor switches for larger scenes.

02 · Exact composite
The original front edit retains the movie pixels, blending and 2D effects.

03 · Pose library
Edit the shared, closed capture meshes here. Changes propagate to every
exposure using that frame. To freeze one exposure, duplicate it and convert
the duplicate to Mesh at the chosen frame. The silhouette is measured.
Thickness and the reverse side are inferred. Z does not measure camera distance.
Keep the media folder beside the blend file.
"""


def main(folder):
    os.chdir(folder)
    spec = json.loads(Path("scene.json").read_text())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    active = bpy.context.scene
    active.name = LAYERS
    configure(active, spec, "motion")
    rig(active, spec)
    active.eevee.taa_render_samples = 5
    source = bpy.data.scenes.new("03 · Pose library")
    source.frame_end = spec["count"]
    meshes = {}
    groups = []
    selected = None
    for number, track in enumerate(spec["tracks"], 1):
        title = track["name"]
        group = collection(active.collection, title)
        bank = collection(source.collection, title + " · captures")
        selector = library(bank, track, title, meshes)
        control = link(group, "Move · " + title, None)
        control.empty_display_type = "CIRCLE"
        control.empty_display_size = 0.45
        control.location = (
            (track["anchor"][0] - 0.5) * spec["width"] / PIXELS,
            (0.5 - track["anchor"][1]) * spec["height"] / PIXELS,
            track["z"] * max(spec["width"], spec["height"]) / PIXELS,
        )
        for k, sample in enumerate(track["exposures"]):
            name = f"{number:02d} · " + (
                f"Echo {k:02d} · −{sample['lag']:03d}f" if k else "Now"
            )
            child = collection(group, name)
            obj, points = exposure(spec, track, sample, name, child, control, selector)
            groups.append((child, group, obj, points))
            if k == 0:
                if selected is None and track["visible"]:
                    selected = obj
                paths = collection(group, f"{number:02d} · Trajectory")
                trail_curve(
                    paths,
                    "Path · " + title,
                    points,
                    control,
                    spec["camera"]["path"],
                    spec["width"],
                )
        group.hide_render = group.hide_viewport = not track["visible"]
    isolations(active, groups)
    reference = bpy.data.scenes.new(REFERENCE)
    configure(reference, spec, "reference")
    screen(reference.collection, spec, "Front · exact composite", spec["reference"])
    target = round(0.86 * (spec["count"] - 1))
    best = max(
        range(spec["count"]),
        key=lambda i: (
            sum(bool(p[i]) for _, group, _, p in groups if not group.hide_render),
            -abs(i - target),
        ),
    )
    active.frame_set(best + 1)
    reference.frame_set(best + 1)
    bpy.data.texts.new("Start here · Time Trails").write(NOTES)
    layout(active, selected)
    result = bpy.ops.wm.save_as_mainfile(
        filepath=str(Path.cwd() / "Time Trails.blend"),
        check_existing=False,
        relative_remap=False,
        compress=True,
    )
    if "FINISHED" not in result:
        raise RuntimeError("Could not save Time Trails.blend.")


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1])
