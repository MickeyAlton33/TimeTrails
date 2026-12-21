import * as T from 'three';

const $ = (id) => document.getElementById(id);
const film = new URLSearchParams(location.search).get('piece') === 'flight';
const name = film ? 'flight' : 'trails';
const title = film ? 'After the Turn' : 'Time Trails';
const duration = film ? 60 : 24;
const controls = film ? [] : ['history', 'spacing', 'backdrop'];
const canvas = $('scene'),
  seek = $('seek');
const clock = (t) => Math.floor(t / 60) + ':' + String(Math.floor(t % 60)).padStart(2, '0');

let toastTimer;
function notify(message) {
  clearTimeout(toastTimer);
  $('toast').textContent = message;
  $('toast').hidden = false;
  toastTimer = setTimeout(() => ($('toast').hidden = true), 2540);
}

function bar(input) {
  const ratio = (input.valueAsNumber - Number(input.min)) / (Number(input.max) - Number(input.min));
  input.style.setProperty('--amount', String(100 * ratio) + '%');
}

async function start() {
  document.body.dataset.work = name;
  document.title = $('title').textContent = title;
  $('tab-' + name).setAttribute('aria-current', 'page');
  $('subject').textContent = film ? 'Short film' : 'Exposure study';
  $('hint').textContent = film
    ? 'A one-minute composition of recorded movement.'
    : 'Drag to orbit. Scroll to zoom. Pause to study a gesture.';
  $('tune').hidden = film;
  if (film) {
    $('loading').textContent = 'Opening the film…';
    canvas.setAttribute('aria-label', title + '. Press Space to pause.');
  }
  seek.max = duration;
  const { create } = film ? await import('./flight.js') : await import('./trails.js');
  const response = await fetch('/settings.json');
  const privateData = response.ok ? await response.json() : {};
  const renderer = new T.WebGLRenderer({
    canvas,
    antialias: true,
    powerPreference: 'high-performance',
    preserveDrawingBuffer: true,
  });
  const piece = await create({ renderer, canvas, privateData });
  let time = 0,
    previous = 0,
    animation = 0,
    dirty = true,
    busy = false,
    seeking = false,
    stopped = false;
  let playing = !matchMedia('(prefers-reduced-motion: reduce)').matches;
  let pointer = null,
    x = 0,
    y = 0,
    sound = false,
    context,
    voice,
    song,
    origin,
    idleTimer;

  const running = () => playing && !seeking && !busy && !document.hidden && !stopped;

  function wake() {
    if (!film) return;
    document.body.classList.remove('idle');
    clearTimeout(idleTimer);
    if (running())
      idleTimer = setTimeout(() => {
        if (running() && pointer === null && !document.activeElement?.matches(':focus-visible')) {
          if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
          document.body.classList.add('idle');
        }
      }, 3400);
  }

  function fit(exporting = false) {
    const w = canvas.clientWidth || 1,
      h = canvas.clientHeight || 1;
    const scale = exporting
      ? Math.min(3840, renderer.capabilities.maxTextureSize) / Math.max(w, h)
      : Math.min(devicePixelRatio || 1, 2, Math.sqrt(2200000 / (w * h)));
    const width = Math.max(1, Math.round(w * scale)),
      height = Math.max(1, Math.round(h * scale));
    renderer.setSize(width, height, false);
    piece.resize(width, height);
    dirty = true;
  }

  function readout() {
    const formatted = clock(time) + ' / ' + clock(duration);
    seek.value = String(time);
    bar(seek);
    $('time').textContent = formatted;
    seek.setAttribute('aria-valuetext', formatted);
    if (film || !piece.art?.active) return;
    // Mark the exact original exposure times above the seek track.
    const exposures = piece.art.active;
    const marks = $('exposures'),
      number = exposures.length + 1;
    const text = number + (number === 1 ? ' frame' : ' frames');
    if ($('subject').textContent !== text) $('subject').textContent = text;
    while (marks.childElementCount > number) marks.lastElementChild.remove();
    while (marks.childElementCount < number) marks.append(document.createElement('i'));
    for (let i = 0; i < number; i++) {
      const t = exposures[i]?.time ?? Math.min(time, piece.art.duration);
      marks.children[i].style.left = ((t / duration) * 100).toFixed(3) + '%';
    }
  }

  function mute() {
    if (!voice) return;
    voice.stop();
    voice.disconnect();
    voice = null;
  }
  function synchronize() {
    dirty = true;
    previous = 0;
    wake();
    mute();
    $('play').setAttribute('aria-label', playing ? 'Pause' : 'Play');
    $('symbol').setAttribute('d', playing ? 'M6 4h4v16H6zM14 4h4v16h-4z' : 'M6 3.5L20 12 6 20.5Z');
    if (sound && song && running()) {
      voice = context.createBufferSource();
      voice.buffer = song;
      voice.loop = true;
      voice.loopEnd = Math.min(song.duration, duration);
      voice.connect(context.destination);
      origin = context.currentTime - time;
      voice.start(0, Math.min(time, duration - 0.001));
    }
  }

  async function toggleAudio() {
    const button = $('audio');
    if (button.disabled) return;
    button.disabled = true;
    try {
      if (!sound) {
        context ||= new AudioContext();
        await context.resume();
        if (!song) {
          const score = await fetch('/music/' + name + '.m4a');
          if (!score.ok) throw Error('Music unavailable');
          song = await context.decodeAudioData(await score.arrayBuffer());
        }
      }
      sound = !sound;
      button.setAttribute('aria-pressed', String(sound));
      button.title = sound ? 'Mute sound (M)' : 'Turn on sound (M)';
      if (sound && !playing) notify('Press play to hear the soundtrack.');
      synchronize();
    } catch (e) {
      notify('Sound unavailable. Check the soundtrack and reload.');
      console.error(e);
    } finally {
      button.disabled = false;
    }
  }

  function paint(elapsed = 0) {
    piece.render(time, elapsed);
    if (renderer.getContext().isContextLost()) throw Error('Lost WebGL context');
    readout();
    dirty = false;
  }
  function fail(error) {
    stopped = true;
    mute();
    cancelAnimationFrame(animation);
    document.body.classList.remove('ready');
    document.body.dataset.ready = 'error';
    $('loading').hidden = false;
    $('loading').textContent = 'Rendering stopped. Reload the page to restart.';
    console.error(error);
  }
  function tick(now) {
    if (stopped) return;
    animation = requestAnimationFrame(tick);
    if (document.hidden || busy) return;
    if (!dirty && (!running() || now - previous < 32)) return;
    const dt = running() && previous ? Math.max(0, (now - previous) / 1000) : 0;
    previous = now;
    if (running())
      time = voice ? (context.currentTime - origin + duration) % duration : (time + dt) % duration;
    try {
      paint(dt);
    } catch (e) {
      fail(e);
    }
  }
  canvas.addEventListener('webglcontextlost', (event) => {
    event.preventDefault();
    fail(Error('The browser released the graphics context.'));
  });

  function adjust(key) {
    const input = $(key),
      value = input.valueAsNumber;
    const label =
      key === 'backdrop' ? Math.round(value * 100) + '%' : Number(value.toFixed(2)) + ' s';
    $(key + 'Value').textContent = label;
    input.setAttribute('aria-valuetext', label);
    piece.control(key, value);
    bar(input);
    dirty = true;
  }
  function tune(show) {
    $('controls').hidden = !show;
    $('tune').setAttribute('aria-expanded', String(show));
  }
  function quiet(on) {
    tune(false);
    document.body.classList.toggle('quiet', on);
    $('restore').hidden = !on;
    (on ? canvas : $('quiet')).focus({ preventScroll: true });
  }
  function reset() {
    piece.reset?.();
    for (const key of controls) {
      $(key).value = $(key).defaultValue;
      adjust(key);
    }
    time = 0;
    synchronize();
    notify(film ? 'Film rewound.' : 'View and exposure settings reset.');
  }
  async function savePicture() {
    if (busy) return;
    busy = true;
    synchronize();
    $('still').disabled = true;
    try {
      fit(true);
      paint();
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
      if (!blob) throw Error('No frame returned');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = title + ' - ' + time.toFixed(2) + 's.png';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      notify('Saved a clean PNG.');
    } catch (e) {
      notify('Could not save this frame.');
      console.error(e);
    } finally {
      $('still').disabled = false;
      fit();
      busy = false;
      synchronize();
    }
  }
  async function fullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch {
      notify('Full screen is unavailable in this browser.');
    }
  }

  function point(event, kind) {
    const bounds = canvas.getBoundingClientRect();
    const a = (event.clientX - bounds.left) / bounds.width,
      b = (event.clientY - bounds.top) / bounds.height;
    piece.pointer?.(kind, a, b, kind === 'move' ? a - x : 0, kind === 'move' ? b - y : 0);
    x = a;
    y = b;
    dirty = true;
  }
  canvas.onpointerdown = (event) => {
    if (busy || pointer !== null || event.button !== 0) return;
    tune(false);
    pointer = event.pointerId;
    canvas.setPointerCapture(pointer);
    point(event, 'down');
  };
  canvas.onpointermove = (e) => {
    if (e.pointerId === pointer) point(e, 'move');
  };
  canvas.onpointerup =
    canvas.onpointercancel =
    canvas.onlostpointercapture =
      (e) => {
        if (e.pointerId !== pointer) return;
        pointer = null;
        piece.pointer?.('up', x, y, 0, 0);
        wake();
      };
  canvas.addEventListener(
    'wheel',
    (e) => {
      if (busy || film || !piece.pointer) return;
      e.preventDefault();
      piece.pointer('wheel', 0.5, 0.5, 0, Math.sign(e.deltaY));
      dirty = true;
    },
    { passive: false },
  );
  canvas.addEventListener('keydown', (e) => {
    if (busy || film || !piece.pointer) return;
    const delta = {
      ArrowLeft: [0.031, 0],
      ArrowRight: [-0.031, 0],
      ArrowUp: [0, 0.036],
      ArrowDown: [0, -0.036],
    }[e.key];
    if (delta) {
      e.preventDefault();
      piece.pointer('down', 0.5, 0.5, 0, 0);
      piece.pointer('move', 0.5, 0.5, ...delta);
      piece.pointer('up', 0.5, 0.5, 0, 0);
      dirty = true;
    } else if (['+', '=', '-', '_'].includes(e.key)) {
      e.preventDefault();
      piece.pointer('wheel', 0.5, 0.5, 0, ['+', '='].includes(e.key) ? -1 : 1);
      dirty = true;
    }
  });
  for (const event of ['pointermove', 'pointerdown', 'keydown', 'focusin'])
    window.addEventListener(event, wake);
  $('play').onclick = () => {
    playing = !playing;
    synchronize();
  };
  $('audio').onclick = toggleAudio;
  $('full').onclick = fullscreen;
  $('reset').onclick = reset;
  $('still').onclick = savePicture;
  $('tune').onclick = () => tune($('controls').hidden);
  $('quiet').onclick = () => quiet(true);
  $('restore').onclick = () => quiet(false);
  for (const key of controls) {
    $(key).oninput = () => adjust(key);
    adjust(key);
  }
  seek.onpointerdown = () => {
    seeking = true;
    synchronize();
  };
  const release = () => {
    if (seeking) {
      seeking = false;
      synchronize();
    }
  };
  for (const action of ['pointerup', 'pointercancel', 'blur'])
    window.addEventListener(action, release);
  seek.oninput = () => {
    time = seek.valueAsNumber;
    readout();
    synchronize();
  };
  document.addEventListener('visibilitychange', synchronize);
  window.addEventListener('resize', () => {
    if (!busy) fit();
  });
  window.addEventListener('keydown', (e) => {
    if (e.repeat || e.ctrlKey || e.metaKey || e.altKey || busy) return;
    if (e.key === 'Escape') {
      if (document.body.classList.contains('quiet')) quiet(false);
      tune(false);
      return;
    }
    if (e.code === 'Space' && e.target.tagName === 'BUTTON') return;
    const shortcut = {
      ' ': 'play',
      m: 'audio',
      f: 'full',
      r: 'reset',
      p: 'still',
      h: $('restore').hidden ? 'quiet' : 'restore',
    };
    const id = shortcut[e.key.toLowerCase()];
    if (id) {
      e.preventDefault();
      $(id).click();
    }
  });

  fit();
  synchronize();
  paint();
  $('loading').hidden = true;
  document.body.classList.add('ready');
  document.body.dataset.ready = 'yes';
  animation = requestAnimationFrame(tick);
  window.addEventListener('pagehide', (event) => {
    if (event.persisted) return;
    stopped = true;
    cancelAnimationFrame(animation);
    clearTimeout(idleTimer);
    mute();
    context?.close();
    piece.dispose?.();
    renderer.dispose();
  });
}

start().catch((error) => {
  console.error(error);
  document.body.dataset.ready = 'error';
  $('loading').textContent = error.message?.includes('video')
    ? error.message
    : 'Could not open the sequence. Check the video export and graphics acceleration, then reload.';
});
