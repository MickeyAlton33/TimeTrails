// The browser and MP4 renderer share this exact scene and camera.
import * as T from '/three.js';

const radians = Math.PI / 180;
const image = async (bytes) => {
  const url = URL.createObjectURL(new Blob([bytes], { type: 'image/jpeg' }));
  try {
    const element = new Image();
    element.src = url;
    await element.decode();
    const texture = new T.Texture(element);
    texture.colorSpace = T.SRGBColorSpace;
    texture.needsUpdate = true;
    return texture;
  } finally {
    URL.revokeObjectURL(url);
  }
};
async function read(url) {
  const r = await fetch(url);
  if (!r.ok) throw Error('Could not load a 3D sample. Check the selected clip.');
  return r.arrayBuffer();
}
async function shell(data) {
  if (!data.byteLength) return null;
  const [n, f] = new Uint32Array(data, 0, 2);
  const [x, y] = new Float32Array(data, 8, 2);
  const vertices = new Float32Array(data, 16, n * 5);
  const faces = new Uint32Array(data, 16 + n * 20, f * 3);
  const pos = new Float32Array(n * 3),
    uv = new Float32Array(n * 2);
  for (let j = 0; j < n; j++) {
    pos.set(vertices.subarray(j * 5, j * 5 + 3), j * 3);
    uv.set(vertices.subarray(j * 5 + 3, j * 5 + 5), j * 2);
  }
  const geo = new T.BufferGeometry();
  geo.setAttribute('position', new T.BufferAttribute(pos, 3));
  geo.setAttribute('uv', new T.BufferAttribute(uv, 2));
  geo.setIndex(new T.BufferAttribute(faces, 1));
  geo.computeVertexNormals();
  const map = await image(data.slice(16 + n * 20 + f * 12));
  return { x, y, geo, map };
}

function surface(e) {
  const palette = (
    e.palette || [
      [0, 0, 0],
      [158, 158, 158],
      [255, 255, 255],
    ]
  ).map((rgb) => new T.Color(...rgb.map((c) => c / 255)).convertSRGBToLinear());
  return new T.ShaderMaterial({
    uniforms: {
      picture: { value: null },
      alpha: { value: e.opacity },
      tint: { value: e.palette ? e.mix : 0 },
      ramp: { value: palette },
    },
    transparent: e.opacity < 0.999,
    depthWrite: e.opacity >= 0.999,
    vertexShader: `
   varying vec2 coord;
   varying vec3 N;
   void main(){
    N=normalize(normalMatrix * normal) * mat3(viewMatrix);
    coord=uv;
    gl_Position=projectionMatrix * modelViewMatrix * vec4(position,1.);
   }
  `,
    fragmentShader: `
   varying vec2 coord;
   varying vec3 N;
   uniform sampler2D picture;
   uniform float alpha,tint;
   uniform vec3 ramp[3];
   void main(){
    vec3 rgb=texture2D(picture,coord).rgb;
    float v=dot(rgb,vec3(0.299,0.587,0.114));
    vec3 dye=v<.342?mix(ramp[0],ramp[1],v/.342):mix(ramp[1],ramp[2],(v-.342)/.658);
    float lum=.8+.36*dot(normalize(N),vec3(-.35,.69,.63));
    gl_FragColor=vec4(lum*mix(rgb,dye,tint),alpha);
    #include <colorspace_fragment>
   }
  `,
  });
}

function xyz(track, entry, origin, spec, camera) {
  const [a, b, x, c, d, y] = entry[2] || track.pose;
  return new T.Vector3(
    a * origin.x + b * origin.y + x - spec.width / 2,
    spec.height / 2 - c * origin.x - d * origin.y - y,
    entry[1] * camera.depth + track.z * Math.max(spec.width, spec.height),
  );
}

export class Stage {
  constructor(canvas, full = false) {
    this.canvas = canvas;
    this.full = full;
    this.renderer = new T.WebGLRenderer({
      canvas,
      antialias: true,
      preserveDrawingBuffer: full,
      powerPreference: 'low-power',
    });
    this.scene = new T.Scene();
    this.camera = new T.OrthographicCamera(-1, 1, 1, -1, 1, 100000);
    this.cache = new Map();
    this.lines = new Map();
    this.objects = [];
    this.paths = [];
    this.back = null;
  }
  reset(spec) {
    for (const { mesh } of this.objects) mesh.material.dispose();
    this.scene.clear();
    this.objects = [];
    this.current = spec;
    for (const track of spec.tracks) {
      if (!track.visible) continue;
      for (const exposure of track.exposures) {
        if (!exposure.opacity) continue;
        const mesh = new T.Mesh(undefined, surface(exposure));
        mesh.visible = false;
        this.objects.push({ mesh, track, exposure });
        this.scene.add(mesh);
      }
    }
    const ratio = this.full ? 1 : Math.min(1, 1200 / Math.max(spec.width, spec.height));
    this.renderer.setSize(Math.round(spec.width * ratio), Math.round(spec.height * ratio), false);
  }
  async sample(id, index) {
    const url = '/space/' + id + '/' + index + (this.full ? '.mesh' : '.proxy');
    const cached = this.cache.get(url) || read(url).then(shell);
    this.cache.delete(url);
    this.cache.set(url, cached);
    try {
      return await cached;
    } catch (err) {
      this.cache.delete(url);
      throw err;
    }
  }
  async background(spec, i, view) {
    if (!view.backdrop) {
      this.scene.background = new T.Color(0x000000);
      return;
    }
    const url = '/space/' + spec.background + '/' + i + (spec.clean ? '.clean' : '.shot');
    if (url !== this.back?.url) {
      const map = await image(await read(url));
      this.back?.map.dispose();
      this.back = { url, map };
    }
    this.scene.background = this.back.map;
  }
  async curves(spec, view) {
    for (const p of this.paths) {
      this.scene.remove(p);
      p.geometry.dispose();
      p.material.dispose();
    }
    this.paths = [];
    if (!view.path) return;
    for (const t of spec.tracks) {
      if (!t.visible) continue;
      if (!this.lines.has(t.id))
        this.lines.set(
          t.id,
          JSON.parse(new TextDecoder().decode(await read('/space/' + t.id + '/0.line'))),
        );
      const centers = this.lines.get(t.id);
      let last;
      const points = [];
      for (const f of t.exposures[0].frames) {
        const center = f && centers[f[0]];
        if (!center) {
          last = null;
          continue;
        }
        const p = xyz(t, f, { x: center[0], y: center[1] }, spec, view);
        if (last) points.push(last, p);
        last = p;
      }
      if (!points.length) continue;
      const line = new T.LineSegments(
        new T.BufferGeometry().setFromPoints(points),
        new T.LineBasicMaterial({ color: 0x96ead6, transparent: true, opacity: 0.78 }),
      );
      this.scene.add(line);
      this.paths.push(line);
    }
  }
  async draw(spec, i, view) {
    if (this.current !== spec) this.reset(spec);
    const { width: w, height: h } = spec;
    const cam = this.camera,
      t = i / Math.max(1, spec.count - 1);
    cam.left = -w / 2;
    cam.right = w / 2;
    cam.top = h / 2;
    cam.bottom = -h / 2;
    cam.zoom = view.zoom;
    cam.rotation.set(
      -view.pitch * radians,
      (view.yaw + view.sweep * t * t * (3 - 2 * t)) * radians,
      0,
      'XYZ',
    );
    cam.position.set(0, 0, 10 * Math.max(w, h)).applyQuaternion(cam.quaternion);
    cam.updateProjectionMatrix();
    await this.background(spec, i, view);
    if (this.pathSpec !== spec || this.depth !== view.depth || this.path !== view.path) {
      await this.curves(spec, view);
      this.pathSpec = spec;
      this.depth = view.depth;
      this.path = view.path;
    }
    // Request at most three uncached shapes at once, even in a dense stack.
    let cursor = 0;
    const worker = async () => {
      while (cursor < this.objects.length) {
        const { mesh, exposure, track } = this.objects[cursor++];
        const entry = exposure.frames[i];
        const asset = entry && (await this.sample(track.id, entry[0]));
        mesh.visible = !!asset;
        if (!asset) continue;
        mesh.geometry = asset.geo;
        mesh.material.uniforms.picture.value = asset.map;
        mesh.position.copy(xyz(track, entry, asset, spec, view));
        const [a, b, , c, d] = entry[2] || track.pose;
        const size = Math.hypot(a, c);
        mesh.rotation.z = Math.atan2(-c, a);
        mesh.scale.set(size, Math.sign(a * d - b * c) * Math.hypot(b, d), size * view.thickness);
      }
    };
    await Promise.all([worker(), worker(), worker()]);
    this.renderer.render(this.scene, cam);
    if (this.renderer.getContext().isContextLost())
      throw Error('WebGL stopped. Try fewer trails or a shorter clip.');
    const keep = Math.max(this.full ? 36 : 64, this.objects.length);
    while (this.cache.size > keep) {
      const key = this.cache.keys().next().value;
      const old = await this.cache.get(key);
      old?.geo.dispose();
      old?.map.dispose();
      this.cache.delete(key);
    }
    this.canvas.dataset.frame = String(i);
  }
}
