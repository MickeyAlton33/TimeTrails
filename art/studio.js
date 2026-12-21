// Time Trails Studio. The source, selections and renders belong to one local
// session. Only trail and audio settings are retained between visits.
const $ = (id) => document.getElementById(id);
const all = (selector) => Array.from(document.querySelectorAll(selector));
const clamp = (x, min, max) => Math.max(min, Math.min(x, max));
const pad = (n) => String(n).padStart(2, '0');
const stamp = (seconds) =>
  Math.floor(seconds / 60) +
  ':' +
  pad(Math.floor(seconds % 60)) +
  '.' +
  pad(Math.floor((seconds * 100 + 0.00001) % 100));
const number = (id) => Number($(id).value);
const pressed = (id, value) => $(id).setAttribute('aria-pressed', String(!!value));
const source = $('source');
const seek = $('seek');
const picker = $('picker');
const sliders = ['count', 'spacing', 'opacity', 'fade', 'mix', 'blur'];
const fields = [
  ...sliders,
  'color',
  'nearColor',
  'farColor',
  'blend',
  'shape',
  'stabilize',
  'audio',
];
const preference = 'time-trails-style-v1';
let step = 0,
  video,
  clip,
  sourceURL,
  sourceReady = false,
  requestId = 0;
let frame = 0,
  original = false,
  playing = false,
  ticker,
  pending = false;
let method = 'click',
  positive = true,
  onlyKeys = false,
  modes,
  review;
let inFlight, queued, shown, latest, drag;
// Snapshots remain on the local server. Duplicates share the immutable source,
// but have independent settings and transforms in this back-to-front array.
const layers = [];
// Retain each previous background by its immutable snapshot ID, so a swap
// can be reversed without reopening a file or redoing any object tracking.
const backgrounds = new Map();
let importingBackground = false;
let selected,
  sourceName,
  savedSelection,
  draftStyle,
  sourceFrame = 0,
  sceneFrame = 0;
let serial = 0,
  placing = false,
  showGuide = true,
  move;
const mixing = () => step === 5;
const timeline = () => (mixing() ? layers[0].meta : clip);
const masked = () => !!clip && clean();
const atLimit = () => layers.length >= 13;
const saved = () => savedSelection === JSON.stringify(payload());
let aim = { x: 0.5, y: 0.5 };
const keys = () => modes[method];
const current = () => keys().get(frame);
const manual = () => method === 'outline';
const selecting = () => step === 2 || step === 3;
const reviewed = () => review?.method === method;
const editable = () => selecting() && !original && !pending && !playing;
const sorted = () => Array.from(keys()).sort((a, b) => a[0] - b[0]);
const payload = () => ({ method, keys: sorted().map(([i, { points }]) => ({ i, points })) });
const clean = () => reviewed() && review.snapshot === JSON.stringify(payload());
const bust = (url) => url + (url.includes('?') ? '&' : '?') + 'v=' + ++requestId;
const newModes = () => ({ click: new Map(), outline: new Map() });
const error = (message) => {
  $('error').hidden = !message;
  $('error').querySelector('span').textContent = message || '';
};
$('error').querySelector('button').onclick = () => error();

// The empty monitor echoes the three ellipses in the mark, with each ring
// recording an earlier position on one winding path.
for (let i = 0; i < 64; i++) {
  const t = i / 63,
    angle = 2 * Math.PI * t;
  const ring = document.createElementNS('http://www.w3.org/2000/svg', 'ellipse');
  const x = 100 + t * 678,
    y = 134 + 32 * Math.sin(angle + 0.53);
  ring.setAttribute('cx', x);
  ring.setAttribute('cy', y);
  ring.setAttribute('rx', 16 + 48 * Math.abs(Math.cos(angle * 1.25 + 0.45)));
  ring.setAttribute('ry', 72 + 32 * Math.sin(angle * 1.5 - 0.41));
  ring.setAttribute(
    'transform',
    'rotate(' + (-54 + 135 * t + 34 * Math.sin(angle)) + ',' + x + ',' + y + ')',
  );
  ring.setAttribute('stroke', 'hsl(' + (186 - 158 * (t * t * (3 - 2 * t))) + ' 76% 76%)');
  ring.setAttribute('opacity', 0.26 + 0.55 * t);
  $('study').append(ring);
}

async function post(route, data, message) {
  if (pending) return;
  pause();
  error();
  pending = true;
  picker.disabled = true;
  const upload = route === 'video';
  const progress = $('busy').querySelector('progress');
  $('job').textContent = message;
  $('percent').textContent = '';
  progress.removeAttribute('value');
  document.querySelector('header').inert = document.querySelector('main').inert = true;
  const spinner = setTimeout(() => ($('busy').hidden = false), route === 'select' ? 230 : 50);
  let done = false,
    checking = false;
  const poll = setInterval(async () => {
    if (checking) return;
    checking = true;
    try {
      const status = await fetch(bust('/api/status'), { cache: 'no-store' }).then((r) => r.json());
      if (done) return;
      if (status.message) $('job').textContent = status.message;
      if (status.progress > 0 && status.progress <= 1) {
        progress.value = status.progress;
        $('percent').textContent = Math.round(status.progress * 100) + '%';
      }
    } catch {
    } finally {
      checking = false;
    }
  }, 800);
  try {
    const r = await fetch('/api/' + route, {
      method: 'POST',
      headers: {
        'X-Time-Trails': '1',
        'Content-Type': upload ? 'application/octet-stream' : 'application/json',
      },
      body: upload ? data : JSON.stringify(data),
    });
    const result = await r.json().catch(() => null);
    if (!r.ok || !result || result.error)
      throw new Error(result?.error || 'The local editor could not finish this action. Try again.');
    return result;
  } catch (e) {
    error(
      e instanceof TypeError
        ? 'The local editor stopped responding. Check that Time Trails is still running.'
        : e.message,
    );
  } finally {
    done = true;
    clearInterval(poll);
    clearTimeout(spinner);
    pending = false;
    picker.disabled = !editable() || shown !== latest;
    $('busy').hidden = true;
    document.querySelector('header').inert = document.querySelector('main').inert = false;
  }
}

function rangeStyle(input) {
  const n = (input.valueAsNumber - Number(input.min)) / Math.max(0.00001, input.max - input.min);
  input.style.setProperty('--played', clamp(n, 0, 1) * 100 + '%');
}
function fit() {
  const data = step === 1 ? video : timeline();
  if (!data) return;
  const well = $('well');
  const k = Math.min(well.clientWidth / data.width, well.clientHeight / data.height);
  $('surface').style.width = data.width * k + 'px';
  $('surface').style.height = data.height * k + 'px';
}
new ResizeObserver(fit).observe($('well'));

// Never fan out preview requests. While the local service finishes one image,
// a scrub or playback advance replaces the one queued behind it.
function requestImage(url) {
  if (url === latest && (inFlight || queued || shown === url)) return;
  latest = queued = url;
  picker.disabled = true;
  if (!inFlight) pump();
}
function pump() {
  if (!queued) return;
  const url = queued;
  queued = null;
  const image = (inFlight = new Image());
  image.id = 'preview';
  image.fetchPriority = 'high';
  image.alt = 'Selected video frame';
  image.draggable = false;
  const delay = setTimeout(() => {
    if (!playing && latest === url) $('loading').hidden = false;
  }, 270);
  function finish(ok) {
    clearTimeout(delay);
    $('loading').hidden = true;
    inFlight = null;
    if (ok && (url === latest || (playing && latest))) {
      $('preview').replaceWith(image);
      shown = url;
      picker.disabled = !editable() || shown !== latest;
      draw();
    } else if (!ok && latest === url) {
      latest = null;
      pause();
      error('Could not load this frame. Move the playhead to try again.');
    }
    pump();
  }
  image.onload = () => finish(true);
  image.onerror = () => finish(false);
  image.src = bust(url);
}
// Orbit instantly on cached meshes. A single queued request follows a scrub.
let spatial = true,
  stage,
  loadingStage = false,
  nextView,
  spaceKey,
  spaceSpec,
  revision = 0;
const orbitFields = ['depth', 'thickness', 'yaw', 'pitch', 'zoom', 'sweep'];
const view3D = () => step >= 4 && spatial && !original;
function camera() {
  return {
    ...Object.fromEntries(orbitFields.map((id) => [id, number(id)])),
    backdrop: $('backdrop').checked,
    path: $('path3D').checked,
  };
}
function spaceData() {
  return mixing() ? { layers: sceneData() } : { settings: settings() };
}
async function drawSpace() {
  if (loadingStage) return;
  loadingStage = true;
  const spinner = setTimeout(() => {
    if (view3D() && !playing) $('loading').hidden = false;
  }, 280);
  try {
    if (!stage) {
      const { Stage } = await import('/space.js');
      stage = new Stage($('space'));
    }
    while (nextView && view3D()) {
      const { job, idx, cam, key } = nextView;
      nextView = null;
      if (spaceKey !== key) {
        const r = await fetch('/api/space', {
          method: 'POST',
          headers: { 'X-Time-Trails': '1', 'Content-Type': 'application/json' },
          body: JSON.stringify(job),
        });
        const result = await r.json();
        if (!r.ok) throw Error(result.error || 'Could not prepare the 3D view.');
        spaceSpec = result;
        spaceKey = key;
      }
      if (!view3D()) break;
      await stage.draw(spaceSpec, idx, cam);
    }
  } catch (e) {
    if (view3D()) {
      pause();
      setSpatial(false);
      error((e.message || 'WebGL is unavailable.') + ' Showing the front edit.');
    }
  } finally {
    clearTimeout(spinner);
    loadingStage = false;
    $('loading').hidden = true;
  }
}
function requestSpace() {
  latest = queued = shown = null;
  $('preview').hidden = true;
  const job = spaceData();
  nextView = { job, idx: frame, cam: camera(), key: revision + JSON.stringify(job) };
  drawSpace();
}
function cameraLabels() {
  for (const id of orbitFields) {
    rangeStyle($(id));
    $(id + 'Value').textContent = ['yaw', 'pitch', 'sweep'].includes(id)
      ? number(id) + '°'
      : number(id).toFixed(2) + '×';
  }
  $('direction').textContent = number('yaw') + '° / ' + number('pitch') + '°';
}
function setSpatial(on, refresh = true) {
  spatial = on;
  $('spatial').hidden = !on;
  $('zControl').hidden = !on;
  $('advancedToggle').hidden = on;
  $('advanced').hidden = on || $('advancedToggle').getAttribute('aria-expanded') !== 'true';
  $('placementHint').textContent = on
    ? 'Use X, Y and Z to position the subject. Drag the picture to orbit.'
    : 'Drag in the preview to place the selected object.';
  $('view3D').setAttribute('aria-pressed', String(on));
  $('view2D').setAttribute('aria-pressed', String(!on));
  $('exportLabel').textContent = on ? '3D MP4' : 'Export MP4';
  $('export').title = on
    ? 'Render this camera and its movement'
    : 'Export the front composite with 2D effects';
  cameraLabels();
  if (refresh) {
    clearCompare();
    resetExport();
    if (mixing()) positionGuide();
    view();
  }
}
function setCamera(changes = {}) {
  for (const [id, value] of Object.entries(changes)) $(id).value = value;
  cameraLabels();
  resetExport();
  clearCompare();
  view();
}
$('view3D').onclick = () => setSpatial(true);
$('view2D').onclick = () => setSpatial(false);
$('face').onclick = () => setCamera({ yaw: 0, pitch: 0, zoom: 1, sweep: 0 });
$('quarter').onclick = () => setCamera({ yaw: 34, pitch: 10, zoom: 0.8, sweep: 0 });
$('edge').onclick = () => setCamera({ yaw: 90, pitch: 0, zoom: 0.76, sweep: 0 });
for (const id of [...orbitFields, 'path3D', 'backdrop']) $(id).oninput = () => setCamera();
let grabbed;
$('space').onpointerdown = (e) => {
  if (!e.isPrimary || e.button !== 0 || pending) return;
  e.currentTarget.setPointerCapture(e.pointerId);
  grabbed = {
    id: e.pointerId,
    x: e.clientX,
    y: e.clientY,
    yaw: number('yaw'),
    pitch: number('pitch'),
  };
};
$('space').onpointermove = (e) => {
  if (!grabbed || grabbed.id !== e.pointerId || pending) return;
  const distance = Math.max(1, e.currentTarget.clientWidth);
  const angle = grabbed.yaw - ((e.clientX - grabbed.x) * 240) / distance;
  setCamera({
    yaw: ((((angle + 540) % 360) + 360) % 360) - 180,
    pitch: clamp(grabbed.pitch + ((e.clientY - grabbed.y) * 180) / distance, -85, 85),
  });
};
$('space').onlostpointercapture = () => {
  grabbed = null;
};
$('space').addEventListener(
  'wheel',
  (e) => {
    if (pending || !view3D()) return;
    e.preventDefault();
    setCamera({ zoom: clamp(number('zoom') * Math.exp(-e.deltaY * 0.002), 0.2, 4) });
  },
  { passive: false },
);

function view() {
  $('space').hidden = !view3D();
  if (view3D()) {
    source.hidden = true;
    return requestSpace();
  }
  nextView = null;
  const local = step === 1 && sourceReady && !video.image;
  source.hidden = !local;
  if (local) {
    latest = queued = null;
    $('preview').hidden = true;
    $('loading').hidden = true;
    return;
  }
  if (step === 1) {
    if (video.image) return requestImage('/poster.jpg?time=0');
    const t = Math.min(number('seek'), Math.max(0, video.duration - 1 / video.fps));
    return requestImage('/poster.jpg?time=' + t.toFixed(4));
  }
  if (mixing()) {
    const data = original ? [{ ...sceneData()[0], trails: false }] : sceneData();
    return requestImage(
      '/mix/' + frame + '.jpg?layers=' + encodeURIComponent(JSON.stringify(data)),
    );
  }
  let url = '/frame/' + frame + '.jpg';
  if (!original) {
    if (step === 4) url = '/preview/' + frame + '.jpg?' + new URLSearchParams(settings());
    else if (current()?.url && !manual() && !clean()) url = current().url;
    else if (reviewed() && (playing || !(manual() && current()))) url = '/marked/' + frame + '.jpg';
  }
  requestImage(url);
}

function menu() {
  const ready = masked();
  all('nav button').forEach((btn) => {
    const target = Number(btn.dataset.go);
    btn.disabled =
      target === 1
        ? !video
        : target === 2
          ? !clip || !!video.image
          : target === 3
            ? !reviewed()
            : target === 4
              ? !ready
              : !layers.length && (!video || $('useBackground').disabled);
    const checked = target < step && !btn.disabled;
    btn.classList.toggle('done', checked);
    if (target === Math.max(1, step)) btn.setAttribute('aria-current', 'step');
    else btn.removeAttribute('aria-current');
    const b = btn.querySelector('b');
    if (checked) b.innerHTML = '<svg><use href="#checkIcon"/></svg>';
    else b.textContent = target;
  });
  const adding = !!layers.length;
  $('useBackground').textContent =
    adding && !importingBackground ? 'Replace background' : 'Use as background';
  $('useSelection').textContent = adding ? 'Add to scene' : 'Use as background';
  $('useSelection').hidden = adding && !ready;
  $('useSelection').disabled = adding && atLimit();
  $('addToScene').hidden = mixing();
  $('addToScene').disabled = atLimit();
  $('addToScene').querySelector('span').textContent = adding ? 'Add to scene' : 'Use as background';
}
function go(next) {
  if (pending) return;
  if (!video) return $('file').click();
  if (next === 5 && !layers.length) return step === 1 ? prepare(true) : snapshot('base');
  pause();
  error();
  original = false;
  pressed('compare', false);
  onlyKeys = false;
  if (mixing() && next !== 5) {
    sceneFrame = frame;
    frame = sourceFrame;
    loadSettings(draftStyle, false);
  } else if (!mixing() && next === 5) {
    sourceFrame = frame;
    frame = sceneFrame;
    draftStyle = settings();
  }
  step = next;
  document.body.dataset.step = step;
  const still = step === 1 && !!video.image;
  const data = step === 1 ? video : timeline();
  $('monitor').style.setProperty('--mediaAspect', data.width / data.height);
  $('import').hidden = $('privacy').hidden = true;
  $('editor').hidden = $('replace').hidden = false;
  $('editor').classList.toggle('inspect', selecting() || mixing());
  $('editor').classList.toggle('mixing', mixing());
  $('trim').hidden = step !== 1;
  $('monitor').classList.toggle('still', still);
  $('transport').hidden = still;
  seek.disabled = $('previous').disabled = $('next').disabled = still;
  $('changeBackground').hidden = !mixing();
  $('trimTitle').textContent = still
    ? 'Image background'
    : importingBackground
      ? 'Video background'
      : 'Choose a clip';
  $('trimGuide').textContent = still
    ? 'Set how long this image stays on screen. Add moving objects in Layers.'
    : importingBackground
      ? 'Choose the moving footage for your background. Existing objects keep their placement and timing.'
      : layers.length
        ? 'Choose the movement to track, then add the object to your scene.'
        : 'Set the start and length. In Layers, this video plays as the background by default.';
  $('startRow').hidden = $('in').hidden = $('useTime').hidden = still;
  $('lengthLabel').textContent = still ? 'Duration' : 'Length';
  $('prepare').hidden = still;
  $('useBackground').className = importingBackground ? 'primary' : 'frame';
  $('prepare').className = importingBackground ? 'frame' : 'primary';
  $('backToScene').hidden = !layers.length;
  $('select').hidden = $('sheet').hidden = !selecting();
  $('effects').hidden = step < 4;
  $('mixer').hidden = $('layerTools').hidden = !mixing();
  $('filename').textContent = $('filename').title = mixing() ? 'Layered scene' : sourceName;
  $('compare').querySelector('span').textContent = mixing() ? 'Solo' : 'Original';
  $('compare').title = mixing()
    ? 'Show only the original background'
    : 'Switch between the original and the edited frame';
  $('compare').disabled = false;
  $('audioText').textContent = mixing() ? 'Keep background audio' : 'Keep original audio in export';
  $('audio').closest('label').hidden = mixing() && !!data.image;
  $('export').title = mixing()
    ? 'Export the layered scene as MP4'
    : 'Export the current clip as MP4';
  $('moveLayer').hidden = $('guides').hidden = true;
  $('trailControls').hidden = false;
  $('placement').hidden = true;
  $('natural').hidden = false;
  $('effectsTitle').textContent = 'Shape the trail';
  setSpatial(spatial, false);
  $('savedSettings').hidden = false;
  resetExport();
  $('compare').hidden = step === 1;
  picker.hidden = !selecting();
  $('dimensions').textContent =
    data.width +
    ' × ' +
    data.height +
    (still ? ' · Image' : ' · ' + Number(data.fps.toFixed(2)) + ' fps');
  $('play').disabled = still || (step === 1 && !sourceReady);
  $('preview').hidden = true;
  latest = shown = queued = null;
  draw();
  seek.max = step === 1 ? data.duration : data.count - 1;
  seek.step = step === 1 ? 0.001 : 1;
  if (selecting()) buildGrid();
  if (step === 4) {
    frame = Math.min(clip.count - 1, Math.max(frame, Math.floor(clip.count * 0.65)));
    paintSettings();
  }
  if (mixing()) {
    buildStack();
    inspectLayer(selected || layers[0]);
  }
  if (step !== 1) marks();
  fit();
  menu();
  jump(step === 1 ? number('start') : frame);
  document.querySelector('aside').scrollTop = 0;
}
all('nav button').forEach((b) => (b.onclick = () => go(Number(b.dataset.go))));

async function open(file, background = false) {
  if (!file || pending) return;
  if (!file.size || file.size > 4 * 1024 ** 3) return error('Choose a video or image up to 4 GB.');
  if (
    video &&
    (modes.click.size || modes.outline.size) &&
    !saved() &&
    !confirm(
      'Open a different file? This clears the current selection and keyframes. Layers already in the scene stay in place.',
    )
  )
    return;
  const result = await post('video', file, 'Opening file…');
  if (!result) return;
  if (mixing()) draftStyle = settings();
  source.onloadeddata = source.onerror = null;
  source.removeAttribute('src');
  source.load();
  if (sourceURL) URL.revokeObjectURL(sourceURL);
  sourceURL = null;
  sourceReady = false;
  video = result;
  importingBackground = background || !!video.image;
  clip = review = null;
  modes = newModes();
  savedSelection = null;
  resetExport();
  source.onloadeddata = () => {
    if (video.image || !sourceURL || source.currentSrc !== sourceURL) return;
    sourceReady = true;
    if (step === 1) {
      $('play').disabled = false;
      source.currentTime = number('seek');
      view();
    }
  };
  source.onerror = () => {
    sourceReady = false;
    if (step === 1) {
      pause();
      $('play').disabled = true;
      view();
    }
  };
  sourceName = file.name;
  if (!video.image) {
    source.src = sourceURL = URL.createObjectURL(file);
    source.load();
  }
  $('start').value = 0;
  $('seconds').value = importingBackground && layers.length ? layers[0].meta.seconds : 5;
  trim();
  go(1);
}
$('choose').onclick = $('replace').onclick = () => $('file').click();
$('file').onchange = () => {
  open($('file').files[0]);
  $('file').value = '';
};
document.addEventListener('dragover', (e) => {
  e.preventDefault();
  if (!pending && e.dataTransfer.types.includes('Files')) $('drop').hidden = false;
});
document.addEventListener('dragleave', (e) => {
  if (!e.relatedTarget) $('drop').hidden = true;
});
document.addEventListener('drop', (e) => {
  e.preventDefault();
  $('drop').hidden = true;
  const background = $('backgroundChooser').open;
  if (background) $('backgroundChooser').close();
  open(e.dataTransfer.files[0], background);
});

function trim() {
  const limit = Math.floor(video.duration * 100) / 100,
    maxStart = Math.max(0, limit - 0.5);
  const start = video.image ? 0 : clamp(number('start'), 0, maxStart);
  const maxLength = Math.max(0.5, Math.min(12, limit - start));
  const length = clamp(number('seconds'), 0.5, maxLength);
  for (const [ids, value, max] of [
    [['start', 'in'], start, maxStart],
    [['seconds', 'length'], length, maxLength],
  ]) {
    for (const id of ids) {
      $(id).max = max.toFixed(2);
      $(id).value = Number(value.toFixed(2));
      if ($(id).type === 'range') rangeStyle($(id));
    }
  }
  $('prepare').disabled = limit < 0.5;
  $('useBackground').disabled = limit < 0.5;
  $('duration').textContent = video.image
    ? 'Choose between 0.5 and 12 seconds.'
    : limit < 0.5
      ? 'Choose a video at least half a second long.'
      : stamp(start) + ' – ' + stamp(start + length) + ' of ' + stamp(video.duration);
}
for (const [id, slider] of [
  ['start', 'in'],
  ['seconds', 'length'],
]) {
  function update() {
    pause();
    trim();
    jump(
      video.image
        ? 0
        : number('start') + (id === 'seconds' ? Math.max(0, number('seconds') - 1 / video.fps) : 0),
    );
  }
  $(id).onchange = update;
  $(slider).oninput = () => {
    $(id).value = $(slider).value;
    update();
  };
}
$('useTime').onclick = () => {
  $('start').value = seek.value;
  $('start').onchange();
};
async function prepare(background = false) {
  if (video.image) background = true;
  trim();
  const start = number('start'),
    seconds = number('seconds');
  if (clip && clip.start === start && clip.seconds === seconds)
    return background ? snapshot('base') : go(2);
  if (
    (modes.click.size || modes.outline.size) &&
    !confirm('Changing the clip range clears your keyframes. Prepare the new range?')
  )
    return;
  const result = await post(
    'prepare',
    { start, seconds },
    video.image ? 'Preparing background…' : 'Preparing video frames…',
  );
  if (!result) return;
  clip = result;
  modes = newModes();
  savedSelection = null;
  frame = 0;
  review = null;
  resetExport();
  if (background) await snapshot('base');
  else go(2);
}
$('prepare').onclick = () => prepare();
$('useBackground').onclick = () => prepare(true);
$('backToScene').onclick = () => go(5);
$('useSelection').onclick = $('addToScene').onclick = () =>
  snapshot(layers.length ? 'object' : 'base');

function marker(pos) {
  const mark = document.createElement('i');
  mark.style.left = pos * 100 + '%';
  $('marks').append(mark);
  return mark;
}
function marks() {
  $('marks').replaceChildren();
  if (step === 1) {
    const clipMark = marker(number('start') / video.duration);
    clipMark.className = 'range';
    clipMark.style.width = Math.min(100, (number('seconds') / video.duration) * 100) + '%';
  } else if (!mixing()) {
    for (const i of keys().keys()) marker(i / (clip.count - 1));
  }
}
function buildGrid() {
  const container = $('grid');
  const aspect = clip.width / clip.height;
  container.style.setProperty('--tileHeight', clamp(138 / aspect, 78, 110) + 'px');
  container.style.setProperty('--smallTileHeight', clamp(94 / aspect, 57, 99) + 'px');
  container.style.setProperty('--tile', clamp(aspect * 83, 66, 136) + 'px');
  const fragment = document.createDocumentFragment();
  const tracked = reviewed();
  for (let i = 0; i < clip.count; i++) {
    const button = document.createElement('button');
    const thumbnail = new Image();
    const label = document.createElement('span');
    const missing = tracked && review.areas[i] <= 0;
    thumbnail.loading = 'lazy';
    thumbnail.fetchPriority = 'low';
    thumbnail.alt = '';
    thumbnail.src = bust((tracked ? '/thumb/' : '/rawthumb/') + i + '.jpg');
    label.textContent = (missing ? '! ' : '') + (i + 1);
    button.title = 'Frame ' + (i + 1) + (missing ? ' — no mask' : '');
    button.setAttribute('aria-label', button.title);
    button.classList.toggle('missing', missing);
    button.append(thumbnail, label);
    button.onclick = () => {
      pause();
      jump(i);
    };
    fragment.append(button);
  }
  container.replaceChildren(fragment);
  $('sheetTitle').textContent = tracked ? 'Tracked frames' : 'Frames';
  const lost = tracked ? review.areas.filter((v) => v <= 0).length : 0;
  $('summary').textContent = lost ? lost + ' without a mask' : clip.count + ' total';
  syncGrid();
}
function syncGrid() {
  if (!keys().size) onlyKeys = false;
  $('keyCount').textContent = keys().size;
  $('filter').disabled = !keys().size;
  pressed('filter', onlyKeys);
  Array.from($('grid').children).forEach((tile, i) => {
    const key = keys().has(i);
    tile.classList.toggle('key', key);
    tile.hidden = onlyKeys && !key;
  });
  $('keyList').replaceChildren();
  for (const [i] of sorted()) {
    const key = document.createElement('button');
    key.textContent = 'Frame ' + (i + 1);
    key.dataset.i = i;
    key.onclick = () => {
      pause();
      jump(i);
    };
    $('keyList').append(key);
  }
  highlight();
  marks();
}
function highlight() {
  const grid = $('grid');
  grid.querySelector('[aria-current]')?.removeAttribute('aria-current');
  const tile = grid.children[frame];
  if (!tile) return;
  tile.setAttribute('aria-current', 'true');
  if (!tile.hidden) {
    const area = grid.getBoundingClientRect(),
      rect = tile.getBoundingClientRect();
    if (rect.top < area.top) grid.scrollTop += rect.top - area.top - 2;
    else if (rect.bottom > area.bottom) grid.scrollTop += rect.bottom - area.bottom + 2;
  }
  for (const key of $('keyList').children) {
    if (Number(key.dataset.i) === frame) key.setAttribute('aria-current', 'true');
    else key.removeAttribute('aria-current');
  }
}
$('filter').onclick = () => {
  onlyKeys = !onlyKeys;
  syncGrid();
};

function draw() {
  $('dots').replaceChildren();
  const line = $('path').querySelector('polyline');
  line.removeAttribute('points');
  if (!selecting() || original || playing || shown !== latest) return;
  const item = current();
  if (!item) return;
  const coords = [];
  for (const { x, y, label } of item.points) {
    const dot = document.createElement('i');
    dot.className = manual() ? 'vertex' : label ? 'positive' : 'negative';
    dot.textContent = manual() ? '' : label ? '+' : '−';
    dot.style.left = x * 100 + '%';
    dot.style.top = y * 100 + '%';
    coords.push(x * 1000 + ',' + y * 1000);
    $('dots').append(dot);
  }
  if (manual()) {
    if (item.closed) coords.push(coords[0]);
    $('path').classList.toggle('closed', !!item.closed);
    line.setAttribute('points', coords.join(' '));
  }
}
function selectionUI() {
  const item = current(),
    n = item?.points.length || 0;
  const fresh = clean(),
    outline = manual();
  const valid =
    keys().size &&
    sorted().every(([, v]) => (outline ? v.closed : v.points.some((p) => p.label === 1)));
  $('selectTitle').textContent = step === 3 ? 'Check the masks' : 'Select an object';
  $('guide').textContent = outline
    ? item?.closed
      ? 'Drag the outline to move it, or drag a corner to adjust it. Choose another frame below to follow the movement.'
      : 'Trace the subject by clicking around it. Close the shape at the first point or double-click. Drag corners to adjust.'
    : step === 3
      ? 'Check the highlighted subject in each frame. Select a frame below and click the subject to correct it.'
      : 'Click inside the subject on a clear frame. Include missed details and exclude the background.';
  pressed('click', !outline);
  pressed('outline', outline);
  $('pointTools').hidden = outline;
  const canCopy = outline && !n && sorted().some(([, v]) => v.closed);
  $('finish').hidden = !outline || canCopy;
  $('copyShape').hidden = !canCopy;
  $('finish').disabled = n < 3 || item?.closed;
  $('finish').textContent = item?.closed ? 'Outline closed' : 'Finish outline';
  $('undo').disabled = $('clear').disabled = !n;
  $('advice').textContent = outline
    ? 'No AI needed. Add an outline when motion changes. Begin at the same feature and trace in the same direction on each frame.'
    : 'Start each keyframe with an Include point. Shift-click to exclude. Switch to Outline for manual control.';
  $('track').querySelector('span').textContent = reviewed() ? 'Track again' : 'Track object';
  $('track').disabled = !valid;
  $('track').hidden = fresh;
  $('continue').hidden = !fresh;
  $('compare').disabled = !(reviewed() || n);
  picker.disabled = !editable() || shown !== latest;
  draw();
}
function editingChanged() {
  resetExport();
  menu();
  syncGrid();
  view();
  selectionUI();
}
function chooseMethod(next) {
  if (method === next || pending) return;
  method = next;
  setTool(true);
  go(reviewed() ? 3 : 2);
}
function setTool(include) {
  positive = include;
  pressed('include', include);
  pressed('exclude', !include);
}
$('click').onclick = () => chooseMethod('click');
$('outline').onclick = () => chooseMethod('outline');
$('include').onclick = () => setTool(true);
$('exclude').onclick = () => setTool(false);

async function updatePoints(points, closed = false) {
  if (pending) return;
  pause();
  error();
  original = false;
  pressed('compare', false);
  if (!points.length) {
    keys().delete(frame);
  } else if (manual()) {
    keys().set(frame, { points, closed });
  } else {
    if (!points.some((p) => p.label === 1))
      return error('Add an Include point on the subject first.');
    const data = await post('select', { method, i: frame, points }, 'Finding the subject…');
    if (!data) return;
    keys().set(frame, { points, url: bust(data.url) });
  }
  editingChanged();
}
function finishOutline() {
  const item = current();
  if (!manual() || !item || item.closed || item.points.length < 3) return;
  const pts = item.points;
  const area = pts.reduce((sum, a, i) => {
    const b = pts[(i + 1) % pts.length];
    return sum + a.x * b.y - b.x * a.y;
  }, 0);
  if (Math.abs(area) < 0.000002) return error('Draw a wider shape around the subject.');
  updatePoints(pts, true);
}
$('finish').onclick = finishOutline;
$('copyShape').onclick = () => {
  const nearest = sorted()
    .filter(([, key]) => key.closed)
    .sort(([a], [b]) => Math.abs(a - frame) - Math.abs(b - frame))[0];
  if (nearest && !current())
    updatePoints(
      nearest[1].points.map((p) => ({ ...p })),
      true,
    );
};
$('undo').onclick = () => {
  if (current()) updatePoints(current().points.slice(0, -1));
};
$('clear').onclick = () => updatePoints([]);

function normalize(event) {
  const r = picker.getBoundingClientRect();
  return {
    x: clamp((event.clientX - r.left) / r.width, 0, 1),
    y: clamp((event.clientY - r.top) / r.height, 0, 1),
  };
}
function nearest(p) {
  if (!current()) return -1;
  const r = picker.getBoundingClientRect();
  return current().points.findIndex(
    (q) => Math.hypot((p.x - q.x) * r.width, (p.y - q.y) * r.height) < 9,
  );
}
function insideShape(p) {
  if (!current()?.closed) return false;
  const pts = current().points;
  let inside = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const a = pts[i],
      b = pts[j];
    if (a.y > p.y !== b.y > p.y && p.x < ((b.x - a.x) * (p.y - a.y)) / (b.y - a.y) + a.x)
      inside = !inside;
  }
  return inside;
}
function place(p, exclude = false) {
  if (!editable()) return;
  const pts = current()?.points || [];
  if (pts.length >= 1024)
    return error('This frame already has 1,024 points. Remove a point or choose another frame.');
  if (manual() && current()?.closed)
    return error('Drag a corner to adjust this outline, or clear the frame to draw again.');
  const point = manual() ? { ...p } : { ...p, label: exclude || !positive ? 0 : 1 };
  updatePoints([...pts, point]);
}
picker.oncontextmenu = (e) => e.preventDefault();
picker.onpointerdown = (e) => {
  if (!editable() || picker.disabled || !e.isPrimary || e.button === 1) return;
  const p = normalize(e);
  aim = p;
  if (!manual()) return place(p, e.shiftKey || e.button === 2);
  const vertex = nearest(p);
  if (vertex >= 0 || insideShape(p)) {
    drag = { frame, vertex, id: e.pointerId, moved: false, origin: p };
    if (vertex < 0) {
      const pts = current().points;
      const xs = pts.map((pt) => pt.x),
        ys = pts.map((pt) => pt.y);
      Object.assign(drag, {
        pts,
        left: -Math.min(...xs),
        right: 1 - Math.max(...xs),
        top: -Math.min(...ys),
        bottom: 1 - Math.max(...ys),
      });
    }
    picker.setPointerCapture(e.pointerId);
  } else place(p);
};
picker.onpointermove = (e) => {
  if (!manual() || picker.disabled) return;
  const p = normalize(e);
  if (!drag || drag.id !== e.pointerId || drag.frame !== frame) {
    picker.style.cursor = nearest(p) >= 0 || insideShape(p) ? 'grab' : 'crosshair';
    return;
  }
  const item = current();
  if (!item) return;
  const q = drag.origin;
  if (
    !drag.moved &&
    Math.hypot((p.x - q.x) * picker.clientWidth, (p.y - q.y) * picker.clientHeight) < 3
  )
    return;
  drag.moved = true;
  if (drag.vertex < 0) {
    const dx = clamp(p.x - q.x, drag.left, drag.right),
      dy = clamp(p.y - q.y, drag.top, drag.bottom);
    item.points = drag.pts.map((pt) => ({ x: pt.x + dx, y: pt.y + dy }));
  } else item.points[drag.vertex] = p;
  picker.style.cursor = 'grabbing';
  draw();
};
function release(e) {
  if (!drag || e.pointerId !== drag.id) return;
  const action = drag;
  drag = null;
  picker.style.cursor = 'crosshair';
  if (action.moved) editingChanged();
  else if (action.vertex === 0 && e.type === 'pointerup') finishOutline();
}
picker.onpointerup = picker.onpointercancel = picker.onlostpointercapture = release;
picker.ondblclick = finishOutline;
picker.onfocus = () => {
  $('aim').style.left = aim.x * 100 + '%';
  $('aim').style.top = aim.y * 100 + '%';
};
picker.onkeydown = (e) => {
  const directions = {
    ArrowLeft: [-1, 0],
    ArrowRight: [1, 0],
    ArrowUp: [0, -1],
    ArrowDown: [0, 1],
  };
  if (directions[e.key]) {
    const [x, y] = directions[e.key];
    const d = e.shiftKey ? 0.002 : 0.02;
    aim = { x: clamp(aim.x + x * d, 0, 1), y: clamp(aim.y + y * d, 0, 1) };
    picker.onfocus();
  } else if (e.key === 'Enter' || e.key === ' ') place(aim, e.shiftKey);
  else return;
  e.preventDefault();
  e.stopPropagation();
};
$('track').onclick = async () => {
  const data = payload();
  const result = await post(
    'track',
    data,
    manual() ? 'Interpolating the outlines…' : 'Following the subject…',
  );
  if (!result) return;
  revision++;
  review = { method, areas: result.areas, snapshot: JSON.stringify(data) };
  resetExport();
  go(3);
};
$('continue').onclick = () => go(4);
$('compare').onclick = () => {
  original = !original;
  pressed('compare', original);
  view();
  if (mixing()) positionGuide();
  if (selecting()) selectionUI();
};

function jump(value) {
  if (!video || pending) return;
  seek.value = clamp(value, 0, Number(seek.max));
  rangeStyle(seek);
  if (step === 1) {
    const t = number('seek');
    if (sourceReady && !playing) source.currentTime = t;
    $('time').textContent = stamp(t);
    $('frame').textContent = stamp(video.duration);
    marks();
  } else {
    frame = number('seek');
    const t = timeline();
    $('time').textContent = stamp(frame / t.fps);
    $('frame').textContent = frame + 1 + ' / ' + t.count;
    if (step >= 4) showCount();
    if (mixing()) $('layerRows').style.setProperty('--cursor', (100 * frame) / (t.count - 1) + '%');
    if (selecting()) highlight();
  }
  view();
  if (selecting()) selectionUI();
}
function pause() {
  if (!playing) return;
  playing = false;
  if (mixing()) positionGuide();
  cancelAnimationFrame(ticker);
  source.pause();
  $('play').querySelector('use').setAttribute('href', '#playIcon');
  $('play').setAttribute('aria-label', 'Play');
  if (selecting()) selectionUI();
}
function toggle() {
  if (!video || pending || $('play').disabled) return;
  if (playing) return pause();
  const first = step === 1 ? number('start') : 0;
  const end = step === 1 ? first + number('seconds') : timeline().count;
  if (number('seek') < first || number('seek') >= end - (step === 1 ? 0.03 : 1)) jump(first);
  playing = true;
  if (mixing()) positionGuide();
  $('play').querySelector('use').setAttribute('href', '#pauseIcon');
  $('play').setAttribute('aria-label', 'Pause');
  if (selecting()) selectionUI();
  const base = number('seek'),
    start = performance.now();
  if (step === 1) source.play().catch(() => pause());
  function tick(t) {
    if (!playing) return;
    const value =
      step === 1 ? source.currentTime : base + Math.floor(((t - start) * timeline().fps) / 1000);
    if (value >= end || (step === 1 && source.ended)) {
      pause();
      jump(step === 1 ? Math.max(first, end - 1 / video.fps) : end - 1);
      return;
    }
    if (value !== number('seek')) jump(value);
    ticker = requestAnimationFrame(tick);
  }
  ticker = requestAnimationFrame(tick);
}
function nudge(direction) {
  if (step === 1 && video.image) return;
  pause();
  jump(number('seek') + direction * (step === 1 ? 1 / video.fps : 1));
}
$('play').onclick = toggle;
$('next').onclick = () => nudge(1);
$('previous').onclick = () => nudge(-1);
seek.oninput = () => {
  pause();
  jump(number('seek'));
};
document.addEventListener('visibilitychange', () => {
  if (document.hidden) pause();
});
document.onkeydown = (e) => {
  if ($('backgroundChooser').open) return;
  if (e.key === 'Escape') {
    error();
    pause();
    return;
  }
  if (pending || !video || e.target.matches('input,select,textarea')) return;
  if (e.key === ' ' && !e.target.matches('button,summary,a')) toggle();
  else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') nudge(e.key === 'ArrowLeft' ? -1 : 1);
  else if (selecting() && (e.metaKey || e.ctrlKey) && e.key === 'z') $('undo').click();
  else return;
  e.preventDefault();
};

function settings() {
  return {
    count: number('count'),
    spacing: number('spacing'),
    opacity: number('opacity'),
    fade: number('fade'),
    mix: number('mix'),
    blur: number('blur'),
    nearColor: $('nearColor').value,
    farColor: $('farColor').value,
    blend: $('blend').value,
    shape: $('shape').value,
    color: $('color').value,
    stabilize: Number($('stabilize').checked),
    audio: Number($('audio').checked),
  };
}
const initialSettings = settings();
function showCount() {
  const count = number('count'),
    spacing = number('spacing');
  if (!count || (mixing() && ($('bypass').checked || !selected.trails))) {
    $('available').textContent = mixing()
      ? $('bypass').checked
        ? 'Trails are off for the whole scene.'
        : 'This layer uses its original colors without trails.'
      : 'Trails are off. The original clip will play and export without trails.';
    return;
  }
  let pos = frame,
    total = timeline().count;
  if (mixing() && selected !== layers[0]) {
    const t = (frame / timeline().fps - selected.start) * selected.speed;
    const index = Math.floor(t * selected.meta.fps + 1e-6);
    if (index < 0 || (index >= selected.meta.count && selected.repeat === 'once')) {
      $('available').textContent = 'This layer is outside its playback range.';
      return;
    }
    total = selected.meta.count;
    pos = selected.repeat === 'loop' ? index % total : Math.min(index, total - 1);
  }
  const visible = Math.min(count, Math.floor(pos / spacing));
  let message =
    visible + ' of ' + count + (count === 1 ? ' pose' : ' poses') + ' available at this frame.';
  if (visible < count) {
    if (Math.floor((total - 1) / spacing) > visible) message += ' Scrub later to see more.';
    else if (spacing > 1) message += ' Shorten spacing to fit more.';
    else message += ' Choose a longer clip for more.';
  }
  $('available').textContent = message;
}
$('advancedToggle').onclick = () => {
  $('advanced').hidden = !$('advanced').hidden;
  $('advancedToggle').setAttribute('aria-expanded', String(!$('advanced').hidden));
  if (!$('advanced').hidden) $('advanced').scrollIntoView({ block: 'nearest' });
};
function resetExport() {
  $('download').hidden = true;
  $('download').removeAttribute('href');
  $('export').hidden = false;
  $('blenderDownload').hidden = true;
  $('blenderDownload').removeAttribute('href');
  $('blender').hidden = false;
}
function paintSettings() {
  const natural =
    $('color').value === 'natural' &&
    $('blend').value === 'normal' &&
    $('shape').value === 'solid' &&
    number('blur') === 0;
  pressed(
    'natural',
    natural && !!number('count') && (!mixing() || (selected.trails && !$('bypass').checked)),
  );
  $('countValue').textContent = number('count') || 'Off';
  $('opacityValue').textContent = Math.round(number('opacity') * 100) + '%';
  $('spacingValue').textContent =
    number('spacing') + (number('spacing') === 1 ? ' frame' : ' frames');
  $('mixValue').textContent = Math.round(number('mix') * 100) + '%';
  $('blurValue').textContent = number('blur') + ' px';
  $('fadeValue').textContent = number('fade') === 0 ? 'Even' : number('fade').toFixed(2);
  $('colorMix').hidden = $('color').value === 'natural';
  $('customColors').hidden = $('color').value !== 'gradient';
  $('gradientStrip').style.background =
    'linear-gradient(90deg,' + $('nearColor').value + ',' + $('farColor').value + ')';
  sliders.forEach((id) => rangeStyle($(id)));
}
function styleChanged(preview = true) {
  resetExport();
  paintSettings();
  if (mixing()) {
    const audio = Number($('audio').checked);
    selected.settings = settings();
    layers[0].settings.audio = audio;
    if (preview) mixChanged();
    return;
  }
  try {
    localStorage.setItem(preference, JSON.stringify(settings()));
  } catch {}
  if (step === 4 && preview) {
    showCount();
    original = false;
    pressed('compare', false);
    view();
  }
}
function loadSettings(data, activate = true) {
  // Earlier workflows only held the original count, spacing, opacity and
  // color, with two export switches. Use initial values for newer controls.
  if (!data || !['count', 'spacing', 'opacity', 'color'].every((k) => k in data))
    throw new Error('Missing settings');
  const v = { ...initialSettings, ...data };
  if (
    !['color', 'blend', 'shape'].every((id) =>
      Array.from($(id).options).some((o) => o.value === v[id]),
    ) ||
    ![v.nearColor, v.farColor].every((c) => typeof c === 'string' && /^#[0-9a-f]{6}$/i.test(c)) ||
    !sliders.every(
      (id) => Number.isFinite(v[id]) && v[id] >= Number($(id).min) && v[id] <= Number($(id).max),
    ) ||
    ![v.spacing, v.count].every(Number.isInteger) ||
    ![0, 1].includes(v.stabilize) ||
    ![0, 1].includes(v.audio)
  )
    throw new Error('Invalid settings');
  for (const id of fields) {
    if ($(id).type === 'checkbox') $(id).checked = !!v[id];
    else $(id).value = v[id];
  }
  if (activate) styleChanged();
  else paintSettings();
}
for (const id of fields) $(id).oninput = () => styleChanged(id !== 'audio');
$('natural').onclick = () => {
  if (!number('count')) $('count').value = 7;
  $('color').value = 'natural';
  $('blend').value = 'normal';
  $('blur').value = 0;
  $('shape').value = 'solid';
  if (mixing()) {
    selected.trails = $('trails').checked = true;
    $('bypass').checked = false;
  }
  styleChanged();
};
try {
  loadSettings(JSON.parse(localStorage.getItem(preference)));
} catch {
  styleChanged(false);
}
$('saveStyle').onclick = () => {
  const blob = new Blob(
    [JSON.stringify({ version: 1, settings: settings(), camera: camera(), spatial }, null, 2)],
    {
      type: 'application/json',
    },
  );
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'time-trails-settings.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 3000);
};
$('loadStyle').onclick = () => $('styleFile').click();
$('styleFile').onchange = async () => {
  const file = $('styleFile').files[0];
  $('styleFile').value = '';
  if (!file) return;
  try {
    if (file.size > 16384) throw new Error('Too large');
    const parsed = JSON.parse(await file.text());
    if (parsed.version !== 1) throw new Error('Unknown version');
    loadSettings(parsed.settings);
    if (parsed.camera) {
      for (const id of orbitFields)
        if (Number.isFinite(parsed.camera[id])) $(id).value = parsed.camera[id];
      $('backdrop').checked = parsed.camera.backdrop !== false;
      $('path3D').checked = !!parsed.camera.path;
    }
    setSpatial(parsed.spatial !== false);
    error();
  } catch {
    error('Choose a settings JSON saved by Time Trails.');
  }
};
const renderAudio = () => Number($('audio').checked && !(mixing() && layers[0].meta.image));
$('export').onclick = async () => {
  const result = spatial
    ? await post(
        'space-movie',
        { ...spaceData(), camera: camera(), audio: renderAudio() },
        'Rendering motion in 3D…',
      )
    : mixing()
      ? await post(
          'mix-export',
          { layers: sceneData(), audio: renderAudio() },
          'Exporting layered scene…',
        )
      : await post('export', settings(), 'Exporting MP4…');
  if (!result) return;
  $('download').href = bust(result.url);
  $('download').hidden = false;
  $('export').hidden = true;
  $('download').focus();
};
$('blender').onclick = async () => {
  const job = mixing() ? { layers: sceneData() } : { settings: settings() };
  job.audio = renderAudio();
  job.camera = camera();
  const result = await post('blender', job, 'Building Blender project…');
  if (!result) return;
  $('blenderDownload').href = bust(result.url);
  $('blenderDownload').hidden = false;
  $('blender').hidden = true;
  $('blenderDownload').focus();
};

// The mix endpoint uses only immutable source IDs and the actual render
// parameters. Display names, thumbnail URLs and local filenames stay here.
const placementDefaults = { x: 0.5, y: 0.5, z: 0, scale: 1, alpha: 1, flip: false, rotation: 0 };
const timingDefaults = { start: 0, speed: 1, repeat: 'loop' };
const placementSliders = ['z', 'scale', 'alpha', 'rotation', 'speed', 'layerStart'];
function sceneData() {
  return layers.map(({ meta, title, file, ...data }) => ({
    ...data,
    trails: data.trails && !$('bypass').checked && data.settings.count > 0,
  }));
}
function clearCompare() {
  original = false;
  pressed('compare', false);
}
async function retire(layer) {
  if (!layer || backgrounds.has(layer.id) || layers.some((l) => l.id === layer.id)) return;
  await post('remove', { id: layer.id }, 'Releasing layer…');
}
async function snapshot(role) {
  if (pending || !clip) return;
  const base = role === 'base';
  const oldBase = layers[0];
  if (
    base &&
    oldBase &&
    !importingBackground &&
    !confirm('Replace the background? The other layers will stay in the scene.')
  )
    return;
  if (!base && (!masked() || atLimit())) return;
  const hasTrack = masked();
  const style = settings();
  const meta = await post(
    'layer',
    { role },
    base ? 'Setting the background…' : 'Adding the object…',
  );
  if (!meta) return;
  if (base && video.image) meta.image = true;
  const layer = {
    id: meta.id,
    meta,
    file: sourceName,
    title: base ? 'Background' : 'Object ' + ++serial,
    settings: { ...style },
    trails: !!meta.tracked && hasTrack,
    visible: true,
    ...placementDefaults,
    ...timingDefaults,
  };
  if (base) {
    layers[0] = layer;
    backgrounds.set(layer.id, layer);
    sceneFrame = hasTrack
      ? Math.min(clip.count - 1, Math.max(frame, Math.floor(clip.count * 0.6)))
      : 0;
  } else layers.push(layer);
  selected = layer;
  if (hasTrack) savedSelection = JSON.stringify(payload());
  go(5);
}

// Importing a different source never rewrites the cutouts in a scene.
// A previously selected background is already a complete, reusable take.
async function useSource(layer) {
  $('backgroundChooser').close();
  if (layer === layers[0]) return;
  const old = layers[0];
  const timestamp = frame / old.meta.fps;
  const meta = await post('background', { id: layer.id }, 'Changing background…');
  if (!meta) return;
  if (layer.meta.image) meta.image = true;
  meta.origin = layer.meta.origin || layer.id;
  const base = {
    id: meta.id,
    meta,
    file: layer.file,
    title: 'Background',
    settings: { ...layer.settings, audio: old.settings.audio },
    trails: false,
    visible: true,
    ...placementDefaults,
    ...timingDefaults,
  };
  backgrounds.set(base.id, base);
  layers[0] = selected = base;
  sceneFrame = frame = Math.min(meta.count - 1, Math.round(timestamp * meta.fps));
  go(5);
}
function backgroundOptions() {
  const choices = document.createDocumentFragment();
  const known = new Set();
  function addChoice(layer, title, current = false) {
    const origin = layer.meta.origin || layer.id;
    if (known.has(origin)) return;
    known.add(origin);
    const option = document.createElement('button');
    option.className = 'backgroundSource';
    option.dataset.source = layer.id;
    option.disabled = current;
    const thumb = new Image();
    thumb.alt = '';
    thumb.src = bust('/layer/' + encodeURIComponent(layer.id) + '.jpg');
    const name = document.createElement('span');
    name.textContent = title;
    const subtitle = document.createElement('small');
    subtitle.textContent = layer.file + ' · ' + Number(layer.meta.seconds.toFixed(2)) + ' s';
    name.append(subtitle);
    option.append(thumb, name);
    if (current) {
      const check = document.createElement('span');
      check.innerHTML = '<svg><use href="#checkIcon"/></svg>';
      option.append(check);
    } else option.onclick = () => useSource(layer);
    choices.append(option);
  }
  const base = layers[0];
  addChoice(base, base.meta.image ? 'Current image' : 'Current video', true);
  for (const layer of layers.slice(1)) {
    const existing = Array.from(backgrounds.values()).find((b) => b.meta.origin === layer.id);
    addChoice(existing || layer, 'Use ' + layer.title + ' source');
  }
  for (const b of [...backgrounds.values()].reverse()) {
    addChoice(b, b.meta.image ? 'Use previous image' : 'Use previous video');
  }
  $('backgroundSources').replaceChildren(choices);
}
$('changeBackground').onclick = () => {
  pause();
  backgroundOptions();
  $('backgroundChooser').showModal();
};
$('closeChooser').onclick = () => $('backgroundChooser').close();
$('chooseBackground').onclick = () => {
  $('backgroundChooser').close();
  $('backgroundFile').click();
};
$('backgroundFile').onchange = () => {
  open($('backgroundFile').files[0], true);
  $('backgroundFile').value = '';
};
function anotherSelection() {
  if (!clip || video.image) return go(1);
  if (
    (modes.click.size || modes.outline.size) &&
    !saved() &&
    !confirm(
      'Start a new selection? Unsaved keyframes will be cleared. Scene layers will stay in place.',
    )
  )
    return;
  modes = newModes();
  review = savedSelection = null;
  setTool(true);
  go(2);
}
$('addObject').onclick = () => {
  pause();
  $('file').click();
};
$('fromMask').onclick = () => snapshot('object');
$('selectAnother').onclick = anotherSelection;

function editScene(layer) {
  selected = layer;
  clearCompare();
  resetExport();
  buildStack();
  inspectLayer(layer);
  view();
}
$('duplicate').onclick = () => {
  if (atLimit() || selected === layers[0]) return;
  const copy = {
    ...selected,
    title: 'Object ' + ++serial,
    settings: { ...selected.settings },
    visible: true,
    x: selected.x < 0.75 ? selected.x + 0.14 : selected.x - 0.14,
  };
  layers.splice(layers.indexOf(selected) + 1, 0, copy);
  editScene(copy);
};
function reorder(direction) {
  const i = layers.indexOf(selected),
    j = i + direction;
  if (i < 1 || j < 1 || j >= layers.length) return;
  [layers[i], layers[j]] = [layers[j], layers[i]];
  editScene(selected);
}
$('layerUp').onclick = () => reorder(1);
$('layerDown').onclick = () => reorder(-1);
$('removeLayer').onclick = async () => {
  const i = layers.indexOf(selected);
  if (i < 1 || !confirm('Remove ' + selected.title + ' from this scene?')) return;
  const [removed] = layers.splice(i, 1);
  editScene(layers[Math.min(i, layers.length - 1)]);
  await retire(removed);
};

function buildStack() {
  const rows = document.createDocumentFragment();
  for (const layer of [...layers].reverse()) {
    const base = layer === layers[0];
    const row = document.createElement('div');
    row.className = 'layerRow';
    const visible = document.createElement('button');
    visible.className = 'visibility';
    visible.innerHTML = layer.visible
      ? '<svg><use href="#eyeIcon"/></svg>'
      : '<svg><use href="#hiddenIcon"/></svg>';
    visible.title = (layer.visible ? 'Hide ' : 'Show ') + layer.title;
    visible.setAttribute('aria-label', visible.title);
    visible.setAttribute('aria-pressed', String(layer.visible));
    visible.disabled = base;
    if (base) visible.title = 'Background';
    visible.onclick = () => {
      layer.visible = !layer.visible;
      editScene(layer);
    };
    const pick = document.createElement('button');
    pick.className = 'layerPick';
    pick.title = layer.file;
    pick.setAttribute('aria-label', 'Edit ' + layer.title);
    const image = new Image();
    image.alt = '';
    image.src = bust('/layer/' + encodeURIComponent(layer.id) + '.jpg');
    const label = document.createElement('span');
    label.className = 'layerName';
    label.textContent = layer.title;
    const detail = document.createElement('small');
    detail.textContent = layer.file;
    label.append(detail);
    const timing = document.createElement('span');
    timing.className = 'layerTime';
    timing.setAttribute('aria-hidden', 'true');
    timing.append(document.createElement('i'));
    const duration = document.createElement('span');
    duration.className = 'layerDuration';
    pick.append(image, label, timing, duration);
    pick.onclick = () => {
      if (original) {
        clearCompare();
        view();
      }
      inspectLayer(layer);
    };
    timing.onclick = (event) => {
      const area = timing.getBoundingClientRect();
      pause();
      jump(Math.round(((event.clientX - area.left) / area.width) * (layers[0].meta.count - 1)));
    };
    timing.title = 'Scrub scene';
    row.append(visible, pick);
    rows.append(row);
  }
  $('layerRows').replaceChildren(rows);
  $('stackTitle').textContent = 'Layers (' + layers.length + ')';
  $('addObject').disabled = atLimit();
  $('fromMask').hidden = !masked();
  $('fromMask').disabled = atLimit();
  $('selectAnother').hidden = !clip || !!video.image;
  $('selectAnother').disabled = atLimit();
  updateRows();
}
function updateRows() {
  const length = layers[0].meta.seconds;
  const i = layers.indexOf(selected);
  $('removeLayer').disabled = i < 1;
  $('duplicate').disabled = i < 1 || atLimit();
  $('layerDown').disabled = i < 2;
  $('layerUp').disabled = i < 1 || i === layers.length - 1;
  for (const [index, row] of Array.from($('layerRows').children).entries()) {
    const l = layers[layers.length - index - 1];
    row.querySelector('.layerPick').setAttribute('aria-pressed', String(l === selected));
    row.classList.toggle('selected', l === selected);
    row.classList.toggle('muted', !l.visible);
    row.classList.toggle('base', l === layers[0]);
    const start = clamp(l.start / length, 0, 1);
    const end =
      l.repeat === 'once' ? clamp((l.start + l.meta.seconds / l.speed) / length, 0, 1) : 1;
    const span = row.querySelector('.layerTime i');
    span.style.left = 100 * start + '%';
    span.style.width = 100 * Math.max(0, end - start) + '%';
    const color = l.settings.color;
    const colors = {
      gradient: l.settings.nearColor + ',' + l.settings.farColor,
      natural: '#63c5b0,#90dfd0',
      warm: '#eaa872,#fa8758',
      cool: '#91b7f7,#84e4ff',
      mono: '#7b8991,#d3d8de',
      spectrum: '#e89c77,#e1a2d7,#9ebef1,#78daca',
    };
    span.style.background =
      l.trails && l.settings.count && !$('bypass').checked
        ? 'linear-gradient(90deg,' + colors[color] + ')'
        : '#77838a';
    row.querySelector('.layerDuration').textContent =
      Number((l.meta.seconds / l.speed).toFixed(2)) + ' s';
  }
}
function inspectLayer(layer) {
  selected = layer;
  placing = layer !== layers[0];
  loadSettings({ ...layer.settings, audio: layers[0].settings.audio }, false);
  $('effectsTitle').textContent = layer.title;
  $('layerSource').textContent = layer.file;
  $('layerSource').title = layer.file;
  $('layerTabs').hidden = !placing;
  $('backgroundHint').hidden = placing;
  $('backgroundHint').textContent = layer.meta.image
    ? 'This still sets the scene size and duration. Use Add object to bring in movement from a video.'
    : 'This video plays behind your objects. It sets the scene size, length and audio.';
  $('trails').checked = layer.trails;
  $('trailToggle').hidden = !layer.meta.tracked;
  $('natural').hidden = !layer.meta.tracked;
  readPlacement();
  inspector();
  updateRows();
  positionGuide();
  const rows = $('layerRows');
  const active = rows.querySelector('.selected');
  const area = rows.getBoundingClientRect(),
    item = active.getBoundingClientRect();
  if (item.top < area.top) rows.scrollTop += item.top - area.top;
  else if (item.bottom > area.bottom) rows.scrollTop += item.bottom - area.bottom;
  document.querySelector('aside').scrollTop = 0;
}
function inspector() {
  pressed('placementTab', placing);
  pressed('trailTab', !placing);
  $('placement').hidden = !placing;
  $('trailControls').hidden = placing || !selected.meta.tracked;
  $('savedSettings').hidden = $('trailControls').hidden;
  showCount();
}
$('placementTab').onclick = () => {
  placing = true;
  inspector();
};
$('trailTab').onclick = () => {
  placing = false;
  inspector();
};
$('bypass').oninput = () => mixChanged();
$('trails').oninput = () => {
  selected.trails = $('trails').checked;
  mixChanged();
};
function mixChanged() {
  paintSettings();
  clearCompare();
  resetExport();
  updateRows();
  showCount();
  positionGuide();
  view();
}

function readPlacement() {
  $('x').value = Number((selected.x * 100).toFixed(1));
  $('y').value = Number((selected.y * 100).toFixed(1));
  for (const field of placementSliders) {
    $(field).value = selected[field === 'layerStart' ? 'start' : field];
    rangeStyle($(field));
  }
  $('repeat').value = selected.repeat;
  $('flip').checked = selected.flip;
  $('zValue').textContent = Math.round((selected.z || 0) * 100) + '%';
  $('scaleValue').textContent = Math.round(selected.scale * 100) + '%';
  $('alphaValue').textContent = Math.round(selected.alpha * 100) + '%';
  $('rotationValue').textContent = selected.rotation + '°';
  $('layerStartValue').textContent = selected.start.toFixed(2) + ' s';
  $('speedValue').textContent = selected.speed.toFixed(2) + '×';
}
function transform(values) {
  if (!mixing() || selected === layers[0] || pending) return;
  Object.assign(selected, values);
  readPlacement();
  mixChanged();
}
for (const key of placementSliders) {
  $(key).oninput = () => transform({ [key === 'layerStart' ? 'start' : key]: number(key) });
}
for (const key of ['x', 'y']) {
  $(key).onchange = () => transform({ [key]: clamp(number(key) / 100, -1, 2) });
}
$('flip').oninput = () => transform({ flip: $('flip').checked });
$('repeat').onchange = () => transform({ repeat: $('repeat').value });
$('resetPosition').onclick = () => transform(placementDefaults);
$('resetTiming').onclick = () => transform(timingDefaults);
function positionGuide() {
  const enabled = !spatial && selected !== layers[0] && selected.visible && !original && !playing;
  $('moveLayer').hidden = !enabled;
  $('guides').hidden = !enabled;
  $('anchor').hidden = !showGuide;
  $('anchor').style.left = 100 * selected.x + '%';
  $('anchor').style.top = 100 * selected.y + '%';
}
$('guides').onclick = () => {
  showGuide = !showGuide;
  pressed('guides', showGuide);
  positionGuide();
};
$('moveLayer').onpointerdown = (e) => {
  if (!e.isPrimary || e.button !== 0 || pending) return;
  const target = e.currentTarget;
  target.setPointerCapture(e.pointerId);
  move = { id: e.pointerId, x: e.clientX, y: e.clientY, fromX: selected.x, fromY: selected.y };
};
$('moveLayer').onpointermove = (e) => {
  if (!move || e.pointerId !== move.id) return;
  const r = e.currentTarget.getBoundingClientRect();
  transform({
    x: clamp(move.fromX + (e.clientX - move.x) / r.width, -1, 2),
    y: clamp(move.fromY + (e.clientY - move.y) / r.height, -1, 2),
  });
};
$('moveLayer').onlostpointercapture = () => {
  move = null;
};
$('moveLayer').onkeydown = (e) => {
  const delta = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[
    e.key
  ];
  if (!delta) return;
  e.preventDefault();
  e.stopPropagation();
  const step = e.shiftKey ? 0.025 : 0.0025;
  transform({
    x: clamp(selected.x + delta[0] * step, -1, 2),
    y: clamp(selected.y + delta[1] * step, -1, 2),
  });
};
