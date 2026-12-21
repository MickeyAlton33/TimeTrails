// Render one scene in one WebGL context. Transfer frames directly to FFmpeg.
import { chromium } from 'playwright';
import { spawn, execFileSync } from 'node:child_process';
import { once } from 'node:events';
import { writeFileSync, readFileSync, statfsSync } from 'node:fs';
import { join } from 'node:path';

const [port, work, taskFile] = process.argv.slice(2);
const {
  name,
  width,
  height,
  seconds,
  fps,
  stills,
  video,
  start = 0,
} = JSON.parse(readFileSync(taskFile));
const frames = seconds * fps;
const browser = await chromium.launch({
  channel: 'chrome',
  headless: true,
  args: ['--enable-gpu', '--use-angle=metal', '--no-first-run'],
});
let encoder;
const stop = () => {
  if (encoder?.exitCode === null) encoder.kill();
};
process.once('SIGTERM', () => {
  stop();
  browser.close().finally(() => process.exit(130));
});
const errors = [];
let checkTime = 0;
function pressure() {
  if (Date.now() - checkTime < 3500) return;
  checkTime = Date.now();
  const stat = statfsSync(work);
  if (stat.bavail * stat.bsize < 2 * 1024 ** 3) throw Error('Below 2 GiB available disk space');
  if (process.platform === 'darwin') {
    const status = +execFileSync('sysctl', ['-n', 'kern.memorystatus_vm_pressure_level'], {
      encoding: 'utf8',
    });
    if (status > 1) throw Error('MEMORY_PRESSURE');
  }
}
try {
  const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 });
  page.on('pageerror', (e) => errors.push(e.message.slice(0, 500)));
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text().slice(0, 700));
  });
  page.on('response', (r) => {
    if (!r.ok()) errors.push(r.status() + ' ' + r.url());
  });
  await page.goto('http://127.0.0.1:' + port + '/?proof=1');
  await page.evaluate(
    async ({ name, fps }) => {
      const T = await import('three');
      const { create } = await import('/' + name + '.js');
      const privateData = await fetch('/settings.json').then((r) => r.json());
      const canvas = document.getElementById('scene');
      const renderer = new T.WebGLRenderer({
        canvas,
        antialias: true,
        powerPreference: 'high-performance',
        preserveDrawingBuffer: true,
      });
      renderer.setSize(innerWidth, innerHeight, false);
      const piece = await create({ renderer, canvas, privateData });
      piece.resize(innerWidth, innerHeight);
      window.captureFrame = (t, still) => {
        piece.render(t, 1 / fps);
        if (renderer.getContext().isContextLost()) throw Error('Lost WebGL context');
        return canvas.toDataURL(still ? 'image/png' : 'image/jpeg', 0.98).split(',')[1];
      };
    },
    { name, fps },
  );
  async function render(t, still = false) {
    pressure();
    const frame = await page.evaluate(([t, still]) => window.captureFrame(t, still), [t, still]);
    if (errors.length) throw Error(errors.join('\n').slice(0, 1500));
    return Buffer.from(frame, 'base64');
  }
  for (const t of stills) {
    writeFileSync(join(work, 'still-' + t + '.png'), await render(t, true));
  }
  if (video) {
    encoder = spawn(
      'ffmpeg',
      [
        '-loglevel',
        'error',
        '-nostdin',
        '-n',
        '-threads',
        '2',
        '-f',
        'mjpeg',
        '-framerate',
        String(fps),
        '-i',
        'pipe:0',
        '-vf',
        'scale=out_color_matrix=bt709:in_color_matrix=bt601:in_range=full:out_range=tv,format=yuv420p',
        '-c:v',
        'libx264',
        '-crf',
        '16',
        '-preset',
        'fast',
        '-threads',
        '4',
        '-movflags',
        '+faststart',
        '-an',
        join(work, 'silent.mp4'),
      ],
      { stdio: ['pipe', 'inherit', 'inherit'] },
    );
    const finished = once(encoder, 'close');
    const stamp = Date.now();
    for (let i = 0; i < frames; i++) {
      const raw = await render(start + i / fps);
      if (!encoder.stdin.write(raw)) await once(encoder.stdin, 'drain');
      if ((i + 1) % (fps * 2) === 0)
        console.log(name, i + 1, '/', frames, 'elapsed', Math.round((Date.now() - stamp) / 1000), 's');
    }
    encoder.stdin.end();
    if ((await finished)[0] !== 0) throw Error('Could not encode film.');
  }
} finally {
  stop();
  await browser.close();
}
