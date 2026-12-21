# Time Trails

Select a moving subject in a video, then orbit its earlier poses in 3D. The original shot keeps playing behind it. You can also bring subjects from other recordings into the same shot.

## Open the editor on a Mac

Use Apple Silicon, Python 3.12 via uv, Node.js with npm, FFmpeg and a current browser. Blender is optional. To build the menu bar launcher and use the separate Vision-based sculpture tools, install Xcode Command Line Tools. The following commands set up a fresh checkout.

```sh
brew install uv node ffmpeg
./setup.command
open 'Time Trails.app'
```

You can also double-click **Launch.command** or run `.venv/bin/python run.py studio --open`. The menu bar launcher opens a browser on this Mac. Use **Time Trails → Show Exports** for finished files or **Quit Time Trails** to stop it. Keep the app in its project folder. Launch.command uses a Terminal window, where Control+C ends the session.

Setup installs the pinned dependencies and downloads the official [SAM 2.1 tiny weights](https://huggingface.co/facebook/sam2.1-hiera-tiny) for optional point-based tracking. For an installation without the model or PyTorch, run `TIME_TRAILS_MANUAL=1 ./setup.command` and use Outline. Setup can be rerun later to enable Click.

## A first shot

1. **Clip** — Drop in the first movie. Set the start and length. This moving range is the default background. Select **Prepare frames** to mark an object in it, or go directly to **Layers** to use it as the stage for other clips.
2. **Select** — Pick a clear frame. In **Click**, place an Include point on the subject. Add points on missed parts and use Exclude on unwanted areas. In **Outline**, draw a closed polygon and finish the outline. You can copy the nearest finished outline, move it and drag its corners on another frame. Manual mode interpolates between outlines and holds the nearest shape outside the keyed range. Add outlines at changes of direction.
3. **Review** — Track the object and check the grid. Click a frame where the mask slips, correct the selection and track again. Pay special attention to motion blur, dark clothing against dark backgrounds, transparent fabric and occlusions.
4. **Trails** — Use **Natural trails** to retain the recorded colors. Set the count, frame spacing, opacity and fade. At a spacing of three, the first echo appears after three frames. Pause and scrub later to see a long trail. Compare with the original. **3D MP4** saves a movie from the current camera.
5. **Layers** — Add objects from new videos, or select another object from the current clip. Set placement and timing for each. Select an individual layer to change its trail independently. Choose **Change background** to switch to another source movie, a new file, a previous background or a still image. A still uses the duration you set. The chosen movie supplies the output dimensions, duration and optional audio. Subjects already filmed in that movie remain visible.

**Export before closing or refreshing.** The current composition lives in the editor session. Keep a single editor tab for a session. The temporary copy of each source and the working masks are removed on normal shutdown. Finished files stay in `runs/exports/`. A downloaded copy may also be in your browser's download folder.

## What you can control

| Control | Range or choices |
| --- | --- |
| Trail count and spacing | Up to 48 previous poses, spaced 1–48 source frames apart. Zero count turns the trail off. |
| Opacity and fade | Set overall intensity and how quickly older poses disappear. Zero fade keeps their strength equal. |
| Color | Original colors, warm, cool, monochrome, spectrum or a gradient between your own two colors. Color mix controls its strength. |
| Rendering | Solid, outline, glow and adjustable blur. Blend with normal, screen, add or lighten. |
| Placement | Drag on the monitor, change X and Y, scale, rotate, mirror, change layer opacity, duplicate, hide and reorder. |
| Timing | Start offset, 0.25×–4× speed, play once, loop or hold. Each source keeps its own clock. |
| Stabilization | Estimate camera motion between frames for the old cutouts. Strong parallax or a large moving foreground can cause drift. |
| Presets | Save or load settings JSON. Try the files in `presets/`. They carry style, camera and audio preferences only. |

The editor works in 0.5–12 second shots from files up to 4 GiB, with up to twelve inserted objects and one background. Decode uses up to 25 fps and a 1920-pixel long edge. The H.264 export fits a 1920 × 1080 envelope or its portrait equivalent, preserving aspect ratio. Proxies use a smaller preview. Playback can skip frames while a complicated stack is previewing. Export processes every output frame. Shorter ranges and fewer layers help on smaller Macs.

## Working in 3D

**3D motion** is the default for Trails and Layers. Drag to orbit or use the camera sliders. Try Side, then play or scrub. X and Y follow the selected object. Increasing Z represents elapsed playback time. A pose 12 source frames back is separated by the time needed to play those 12 frames at that layer's speed. Holds stop the movement. Loops start a new lap in time and cuts reset the visible history.

- **Time depth** stretches the history. **Body thickness** sets how much volume each individual silhouette has. Use **Z offset** under Placement to move just one imported object along the time axis.
- **Camera & stage** controls angle, tilt, zoom, optional trajectory lines, the playing backdrop and camera travel. A travel of 90° adds a quarter turn over the movie. Disable the backdrop to see the subjects on black. The first movie supplies the default backdrop and optional audio.
- **3D MP4** renders every frame with the chosen camera through a local Chrome WebGL session. Check Chrome, Node and the installed npm dependencies if the view cannot initialize. The small preview uses lower-resolution shapes and textures.
- **Front edit** restores the source-camera composite, direct drag placement, screen/add/lighten blends, outline, glow and blur. Use this mode for a pixel-aligned video composite. 3D uses actual surfaces and approximates palette changes with a color ramp. It preserves the separate trail count, interval, opacity, color, fade, stabilization and timing for each take.

Each usable video mask becomes a closed textured mesh. A distance field estimates its thickness and the back repeats the captured colors. This represents the motion of a silhouette in time. A single view does not measure the subject's true depth, hidden anatomy or distance from the camera. When a subject is selected from the backdrop movie, the 3D view estimates the pixels behind it from nearby frames and inpainting. Occlusion, motion blur, camera movement and changing light can leave visible artifacts.

## Blender

Install Blender in Applications or put `blender` on PATH. Use **Blender project** then **Save Blender ZIP**. Extract the entire archive, keep `media/` beside `Time Trails.blend` and open the blend file. Tested with Blender 5.3.

- **01 · Motion in time** has a 3D mesh object for every live subject and each delayed exposure, with independent XYZ motion keys, a named collection, visibility and an opacity control. Scrub or press Space. Orbit with the middle mouse button. Numpad 0 returns to the animated camera. Use Delta Transform for lasting offsets. Scale a subject's Move control on Z to stretch its history. The View Layer menu includes solo views for projects of up to 32 exposures. Larger projects still have individual collections.
- **02 · Exact composite** keeps the original front edit as a separate sequence for matching 2D effects.
- **03 · Pose library** holds the sampled meshes. Each exposure selects its own frame through Geometry Nodes. Editing a source mesh affects every instance of that pose. Duplicate and convert a single exposure to Mesh to keep a snapshot.

The archive includes recorded imagery and any selected soundtrack. Share it only if you intend to share those assets.


## Separate 3D study and film

**Sculpture.command** selects a movie for the orbitable 24-second exposure study and the one-minute film. It uses the original motion and plays a synthesized stereo score. Use the command line to choose a particular range, keep several named projects, or add two optional shots.

```sh
source .venv/bin/activate
python run.py --project dance prepare main.mov --start 2 --seconds 8 --mode person
python run.py --project dance prepare opening.mov --role portrait --mode light
python run.py --project dance prepare jump.mov --role crossing --mode person
python run.py --project dance serve --open
python run.py --project dance render --width 1920
python run.py --project dance render --film --width 1920 --out runs/film
python run.py --project dance render --film --width 3840 --poster --stills 14 43 49
```

Use `--mode subject` or `person` on macOS 14 or newer with Vision, `motion` for a fixed camera or `light` and `dark` for contrast mattes. Auto tries Vision then a motion matte. The player and exporter use Three.js and Chrome. A project has one prepared sequence per role. Preparing another clip in that role replaces its cache.

## Implementation and privacy

Point selection uses [Meta SAM 2](https://github.com/facebookresearch/sam2) through [Transformers](https://huggingface.co/docs/transformers/model_doc/sam2_video). It runs locally on Metal where available and supports CPU inference with `TIME_TRAILS_DEVICE=cpu`. Manual outlines, blending and camera registration use NumPy and OpenCV. FFmpeg decodes and encodes the media. The editor listens on the loopback interface. It does not send recordings to a model service.

The source distribution excludes recordings, frames, weights, caches, exports and local app bundles. A prepared 3D study stays locally in `runs/<project>/`. Keep your own recordings and outputs outside the tracked source tree.

For a quick local check, run `.venv/bin/python -m unittest discover -s tests`. The tests use generated arrays and exercise layer order, timing, masks, interpolation, foreground protection, blend modes, closed surfaces, time offsets and Blender media reuse.
