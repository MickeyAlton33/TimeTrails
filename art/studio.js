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
  const data = step === 1 ? video : clip;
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
function view() {
  const local = step === 1 && sourceReady;
  source.hidden = !local;
  if (local) {
    latest = queued = null;
    $('preview').hidden = true;
    $('loading').hidden = true;
    return;
  }
  if (step === 1) {
    const t = Math.min(number('seek'), Math.max(0, video.duration - 1 / video.fps));
    return requestImage('/poster.jpg?time=' + t.toFixed(4));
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
  const ready = !!clip && clean();
  all('nav button').forEach((btn) => {
    const target = Number(btn.dataset.go);
    btn.disabled =
      target === 1 ? !video : target === 2 ? !clip : target === 3 ? !reviewed() : !ready;
    const checked = target < step;
    btn.classList.toggle('done', checked);
    if (target === Math.max(1, step)) btn.setAttribute('aria-current', 'step');
    else btn.removeAttribute('aria-current');
    const b = btn.querySelector('b');
    if (checked) b.innerHTML = '<svg><use href="#checkIcon"/></svg>';
    else b.textContent = target;
  });
}
function go(next) {
  if (pending) return;
  if (!video) return $('file').click();
  pause();
  error();
  original = false;
  pressed('compare', false);
  onlyKeys = false;
  step = next;
  document.body.dataset.step = step;
  const data = step === 1 ? video : clip;
  $('monitor').style.setProperty('--mediaAspect', data.width / data.height);
  $('import').hidden = $('privacy').hidden = true;
  $('editor').hidden = $('replace').hidden = false;
  $('editor').classList.toggle('inspect', selecting());
  $('trim').hidden = step !== 1;
  $('select').hidden = $('sheet').hidden = !selecting();
  $('effects').hidden = step !== 4;
  $('compare').hidden = step === 1;
  picker.hidden = !selecting();
  $('dimensions').textContent =
    data.width + ' × ' + data.height + ' · ' + Number(data.fps.toFixed(2)) + ' fps';
  $('play').disabled = step === 1 && !sourceReady;
  $('preview').hidden = true;
  latest = shown = queued = null;
  draw();
  seek.max = step === 1 ? data.duration : data.count - 1;
  seek.step = step === 1 ? 0.001 : 1;
  if (selecting()) buildGrid();
  if (step === 4) frame = Math.min(clip.count - 1, Math.max(frame, Math.floor(clip.count * 0.65)));
  fit();
  menu();
  jump(step === 1 ? number('start') : frame);
  document.querySelector('aside').scrollTop = 0;
}
all('nav button').forEach((b) => (b.onclick = () => go(Number(b.dataset.go))));

async function open(file) {
  if (!file || pending) return;
  if (!file.size || file.size > 4 * 1024 ** 3) return error('Choose a video up to 4 GB.');
  if (
    video &&
    (modes.click.size || modes.outline.size) &&
    !confirm('Open a different video? This clears the current selection and keyframes.')
  )
    return;
  const result = await post('video', file, 'Opening video…');
  if (!result) return;
  if (sourceURL) URL.revokeObjectURL(sourceURL);
  sourceReady = false;
  video = result;
  clip = review = null;
  modes = newModes();
  resetExport();
  source.onloadeddata = () => {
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
  $('filename').textContent = $('filename').title = file.name;
  source.src = sourceURL = URL.createObjectURL(file);
  source.load();
  $('start').value = 0;
  $('seconds').value = 5;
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
  open(e.dataTransfer.files[0]);
});

function trim() {
  const limit = Math.floor(video.duration * 100) / 100,
    maxStart = Math.max(0, limit - 0.5);
  const start = clamp(number('start'), 0, maxStart);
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
  $('duration').textContent =
    limit < 0.5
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
    jump(number('start') + (id === 'seconds' ? Math.max(0, number('seconds') - 1 / video.fps) : 0));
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
$('prepare').onclick = async () => {
  trim();
  const start = number('start'),
    seconds = number('seconds');
  if (clip && clip.start === start && clip.seconds === seconds) return go(2);
  if (
    (modes.click.size || modes.outline.size) &&
    !confirm('Changing the clip range clears your keyframes. Prepare the new range?')
  )
    return;
  const result = await post('prepare', { start, seconds }, 'Preparing video frames…');
  if (!result) return;
  clip = result;
  modes = newModes();
  frame = 0;
  review = null;
  resetExport();
  go(2);
};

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
  } else {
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
  review = { method, areas: result.areas, snapshot: JSON.stringify(data) };
  resetExport();
  go(3);
};
$('continue').onclick = () => go(4);
$('compare').onclick = () => {
  original = !original;
  pressed('compare', original);
  view();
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
    $('time').textContent = stamp(frame / clip.fps);
    $('frame').textContent = frame + 1 + ' / ' + clip.count;
    if (step === 4) showCount();
    if (selecting()) highlight();
  }
  view();
  if (selecting()) selectionUI();
}
function pause() {
  if (!playing) return;
  playing = false;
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
  const end = step === 1 ? first + number('seconds') : clip.count;
  if (number('seek') < first || number('seek') >= end - (step === 1 ? 0.03 : 1)) jump(first);
  playing = true;
  $('play').querySelector('use').setAttribute('href', '#pauseIcon');
  $('play').setAttribute('aria-label', 'Pause');
  if (selecting()) selectionUI();
  const base = number('seek'),
    start = performance.now();
  if (step === 1) source.play().catch(() => pause());
  function tick(t) {
    if (!playing) return;
    const value =
      step === 1 ? source.currentTime : base + Math.floor(((t - start) * clip.fps) / 1000);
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
  const visible = Math.min(count, Math.floor(frame / spacing));
  let message =
    visible + ' of ' + count + (count === 1 ? ' pose' : ' poses') + ' available at this frame.';
  if (visible < count) {
    if (Math.floor((clip.count - 1) / spacing) > visible) message += ' Scrub later to see more.';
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
}
function styleChanged(preview = true) {
  resetExport();
  $('countValue').textContent = number('count');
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
function loadSettings(data) {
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
  styleChanged();
}
for (const id of fields) $(id).oninput = () => styleChanged(id !== 'audio');
try {
  loadSettings(JSON.parse(localStorage.getItem(preference)));
} catch {
  styleChanged(false);
}
$('saveStyle').onclick = () => {
  const blob = new Blob([JSON.stringify({ version: 1, settings: settings() }, null, 2)], {
    type: 'application/json',
  });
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
    error();
  } catch {
    error('Choose a settings JSON saved by Time Trails.');
  }
};
$('export').onclick = async () => {
  const result = await post('export', settings(), 'Exporting MP4…');
  if (!result) return;
  $('download').href = bust(result.url);
  $('download').hidden = false;
  $('export').hidden = true;
  $('download').focus();
};
