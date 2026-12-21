// One local WebGL context. No frame queue on disk.
import { chromium } from 'playwright';
import { readFileSync } from 'node:fs';
import { once } from 'node:events';

const [port, job] = process.argv.slice(2);
const spec = JSON.parse(readFileSync(job));
const browser = await chromium.launch({
  channel: 'chrome',
  headless: true,
  args: ['--enable-gpu', '--use-angle=metal', '--no-first-run'],
});
process.once('SIGTERM', () => browser.close().finally(() => process.exit(130)));
try {
  const page = await browser.newPage({ viewport: { width: spec.width, height: spec.height } });
  page.on('pageerror', (err) => console.error(err.message));
  page.on('console', (msg) => {
    if (msg.type() === 'error') console.error(msg.text());
  });
  await page.goto('http://127.0.0.1:' + port + '/space-stage');
  await page.evaluate(async (spec) => {
    const { Stage } = await import('/space.js');
    const stage = new Stage(document.querySelector('canvas'), true);
    window.draw = async (i) => {
      await stage.draw(spec, i, spec.camera);
      return stage.canvas.toDataURL('image/jpeg', 0.99).split(',')[1];
    };
  }, spec);
  for (let i = 0; i < spec.count; i++) {
    const result = Buffer.from(await page.evaluate((i) => window.draw(i), i), 'base64');
    const header = Buffer.alloc(4);
    header.writeUInt32LE(result.length);
    process.stdout.write(header);
    if (!process.stdout.write(result)) await once(process.stdout, 'drain');
  }
} finally {
  await browser.close();
}
