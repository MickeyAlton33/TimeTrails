"""Build a portable Time Trails project in Blender 5.3.

blender --background --factory-startup --python-exit-code 1 --python art/blender_scene.py -- FOLDER
"""

import json
import os
from pathlib import Path
import sys

import bpy

PIXELS = 100.0
LAYERS = "01 · Editable layers"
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


def fade_control(control, key, socket):
    """Expose a normal keyframeable slider on the parent without Python expressions."""
    control[key] = 1.0
    control.id_properties_ui(key).update(
        min=0.0, max=1.0, default=1.0, subtype="FACTOR"
    )
    driver = socket.driver_add("default_value").driver
    driver.type = "AVERAGE"
    target = driver.variables.new().targets[0]
    target.id = control
    target.data_path = f'["{key}"]'


def material(name, path, count, control, slider):
    file, relative = media(path)
    image = bpy.data.images.load(file, check_existing=False)
    image.name = name
    image.source = "SEQUENCE"
    image.filepath_raw = relative
    image.colorspace_settings.name = "sRGB"
    image.alpha_mode = "STRAIGHT" if file.lower().endswith(".png") else "NONE"

    mat = bpy.data.materials.new(name)
    tree = mat.node_tree
    tree.nodes.clear()

    def node(kind, x, y):
        item = tree.nodes.new("ShaderNode" + kind)
        item.location = (x, y)
        return item

    texture = node("TexImage", -700, 40)
    texture.image = image
    texture.extension = "CLIP"
    texture.interpolation = "Linear" if control else "Closest"
    user = texture.image_user
    user.frame_start = 1
    user.frame_offset = 0
    user.frame_duration = count
    user.use_auto_refresh = True
    user.use_cyclic = False

    link = tree.links.new
    emission = node("Emission", -150, 40)
    link(texture.outputs["Color"], emission.inputs["Color"])
    output = emission
    if control:
        mat.surface_render_method = "BLENDED"
        mask = node("Math", -350, 320)
        mask.label = slider
        mask.operation = "MULTIPLY"
        link(texture.outputs["Alpha"], mask.inputs[0])
        fade_control(control, slider, mask.inputs[1])
        clear = node("BsdfTransparent", -150, 180)
        output = node("MixShader", 75, 160)
        link(mask.outputs[0], output.inputs[0])
        link(clear.outputs[0], output.inputs[1])
        link(emission.outputs[0], output.inputs[2])
    target = node("OutputMaterial", output.location.x + 220, output.location.y)
    link(output.outputs[0], target.inputs["Surface"])
    tree.nodes.active = texture
    return mat


def plane(collection, spec, name, path, z=0, control=None, slider=None):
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
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    if control:
        obj.parent = control
        # Subtract the static pivot to center the unmodified canvas in camera.
        obj.location = (-control.location.x, -control.location.y, z)
    mesh.materials.append(material(name, path, spec["count"], control, slider))
    return obj


def animate(obj, motion, count):
    if len(motion) != count:
        raise ValueError(f"Expected one movement sample per frame for {obj.name}.")
    x, y, _ = obj.location
    for frame, (dx, dy) in enumerate(motion, start=1):
        obj.location.x = x + dx / PIXELS
        obj.location.y = y - dy / PIXELS
        for axis in (0, 1):
            obj.keyframe_insert(
                data_path="location", index=axis, frame=frame, group="Motion"
            )
    animation = obj.animation_data
    animation.action.name = "Motion · " + obj.name
    strip = animation.action.layers[0].strips[0]
    for curve in strip.channelbag(animation.action_slot).fcurves:
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"


def layer(scene, spec, track, index):
    base = track["role"] == "base"
    role = "Background" if base else "Subject"
    name = " ".join(track["name"].split())[:32] or role
    title = f"{index:02d} · {name}"
    collection = bpy.data.collections.new(title)
    scene.collection.children.link(collection)
    control = bpy.data.objects.new("Move " + title, None)
    collection.objects.link(control)
    control.empty_display_type = "CIRCLE"
    control.empty_display_size = min(spec["width"], spec["height"]) / (8 * PIXELS)
    control.location = (
        (track.get("x", 0.5) - 0.5) * spec["width"] / PIXELS,
        (0.5 - track.get("y", 0.5)) * spec["height"] / PIXELS,
        (index - 1) * 2.0,
    )
    # Larger Z is closer to the camera. Base trails sit over the intact
    # background. Every other trail belongs just behind its own live subject.
    live = plane(
        collection,
        spec,
        role + " " + title,
        track["live"],
        0 if base else 1,
        control,
        role + " opacity",
    )
    if track.get("motion") is not None:
        animate(live, track["motion"], spec["count"])
    if track.get("trails"):
        plane(
            collection,
            spec,
            "Trails " + title,
            track["trails"],
            1 if base else 0,
            control,
            "Trails opacity",
        )
    hidden = not track.get("visible", True)
    collection.hide_viewport = collection.hide_render = hidden
    return None if hidden else control


def layout(scene, selected):
    scene.frame_set(scene.frame_end // 2 + 1)
    bpy.context.view_layer.update()
    if selected:
        selected.select_set(True)
        bpy.context.view_layer.objects.active = selected
    for area in bpy.context.screen.areas:
        space = area.spaces.active
        if area.type == "VIEW_3D":
            space.region_3d.view_perspective = "CAMERA"
            space.overlay.show_overlays = False
            space.shading.type = "MATERIAL"
            space.shading.use_scene_world = True
        elif area.type == "PROPERTIES" and selected:
            space.context = "OBJECT"
        elif area.type == "OUTLINER":
            space.show_restrict_column_viewport = True
            space.show_restrict_column_render = True


NOTES = """TIME TRAILS

Press Space to play. Use the scene selector at the top right to switch views.

01 · Editable layers
Select a Move control in the Outliner. G moves an entire take, R Z rotates
it, and S scales it around the original placement. One unit equals 100 pixels.
Use Object Properties → Custom Properties to keyframe the opacity sliders.
Select a Subject child to edit its sampled X and Y motion in the Graph Editor.
Trails are baked separately. Moving a single key does not regenerate them.
Use the collection monitor and camera switches for viewport and render visibility.
Hide the background collection to render cutouts with transparent backgrounds.

02 · Exact composite
This scene plays the exported composite as one image sequence. Compare it
with your edits here. Blender mixes the editable planes in linear light, so
blended edges and artistic trail effects can differ between scenes.

Keep the media folder next to this file when moving or sharing the project.
Both scenes render PNG sequences to separate subfolders inside renders.
"""


def main(folder):
    os.chdir(folder)
    spec = json.loads(Path("scene.json").read_text(encoding="utf-8"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    editable = bpy.context.scene
    editable.name = LAYERS
    configure(editable, spec, "layers")
    selected = None
    for index, track in enumerate(spec["tracks"], 1):
        selected = layer(editable, spec, track, index) or selected

    reference = bpy.data.scenes.new(REFERENCE)
    configure(reference, spec, "reference")
    plane(reference.collection, spec, "Original composite", spec["reference"])
    reference.frame_set(spec["count"] // 2 + 1)
    bpy.data.texts.new("Start here · Time Trails").write(NOTES)
    layout(editable, selected)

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
