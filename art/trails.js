// Sampled exposure volume. Each retained layer is a real motion matte and RGB
// frame stored at a fixed plane in time. Seeking only changes which are visible.
import * as T from 'three';

const { sin, cos, tan, PI } = Math;
const clamp = T.MathUtils.clamp;
const ease = T.MathUtils.smoothstep;
const mix = T.MathUtils.lerp;
const V = (x = 0, y = 0, z = 0) => new T.Vector3(x, y, z);
const sec = 21.6; // The end of the 24 second camera move holds the last exposure.

export async function readSequence(renderer, prefix = '/private/') {
  const response = await fetch(prefix + 'sequence.json');
  if (!response.ok) throw Error('Choose a video and prepare its motion masks first.');
  const data = await response.json();
  if (!(data.width > 0 && data.height > 0 && data.frames?.length))
    throw Error('No video samples found.');
  const count = data.frames.length;
  const loader = new T.TextureLoader();
  const textures = Array(count);
  let next = 0;
  // Limit decoding in flight so opening a movie doesn't trigger a burst of
  // full-size WebP decodes on integrated GPUs.
  async function worker() {
    while (next < count) {
      const i = next++,
        index = Number(data.frames[i].index);
      if (!Number.isSafeInteger(index) || index < 0) throw Error('Invalid exposure number.');
      const map = await loader.loadAsync(prefix + 'frame-' + index + '.webp');
      map.premultiplyAlpha = false;
      map.colorSpace = T.SRGBColorSpace;
      map.minFilter = T.LinearMipmapLinearFilter;
      map.anisotropy = Math.min(4, renderer.capabilities.getMaxAnisotropy());
      textures[i] = map;
    }
  }
  const tasks = Array.from({ length: Math.min(count, 4) }, worker);
  try {
    await Promise.all(tasks);
  } catch (e) {
    next = count;
    await Promise.allSettled(tasks);
    textures.forEach((m) => m.dispose());
    throw e;
  }
  return { textures, data, count };
}

const vertex = `
  varying vec2 coords;
  varying vec2 local;
  uniform vec4 crop;
  void main(){
    local=uv;
    coords=crop.xy+uv*crop.zw;
    gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);
  }`;

const sample = `
  uniform sampler2D stillA,stillB;
  uniform float fraction;
  varying vec2 coords;
  varying vec2 local;
  vec4 exposure(vec2 uv,float level){
    vec4 a=textureLod(stillA,uv,level);
    if(fraction<.00001)return a;
    vec4 b=textureLod(stillB,uv,level);
    return mix(a,b,fraction);
  }
  float filmLuma(vec3 c){return dot(c,vec3(.2126,.7152,.0722));}
  vec3 spectral(float age){
    vec3 honey=vec3(1.,.474,.147);
    vec3 rose=vec3(.924,.304,.225);
    vec3 slate=vec3(.212,.302,.672);
    vec3 ice=vec3(.074,.742,.963);
    return mix(mix(honey,rose,smoothstep(.04,.366,age)),
        mix(slate,ice,smoothstep(.41,.895,age)),smoothstep(.21,.64,age));
  }`;

// Use the alpha pyramid for fine edge light and a broad corona separately.
// Actual frame color is retained in the subject, including historical poses.
const exposureFragment =
  sample +
  `
  uniform float age, key, leader, opacity;
  uniform vec2 pixel;
  uniform vec4 crop;
  void main(){
    vec2 p=coords;
    float footprint=max(length(dFdx(p)/pixel),length(dFdy(p)/pixel));
    float level=clamp(log2(max(1.,footprint))-.29,0.,3.4);
    vec4 a=exposure(p,level);
    vec4 inner=exposure(p,max(1.65,level+.64));
    vec4 outer=exposure(p,max(3.48,level+1.76));
    // Vision masks may have partial opacity throughout a shadowed face.
    // Only a change of coverage across the image earns an edge light.
    float gradient=length(vec2(dFdx(inner.a),dFdy(inner.a)));
    float hold=outer.a+inner.a+a.a;
    if(hold<.026)discard;
    if(fraction>.00001){
      // A temporal dissolve in coverage space keeps the exposed foreground
      // color clean even as it moves onto a formerly transparent pixel.
      vec4 lo=textureLod(stillA,p,level),hi=textureLod(stillB,p,level);
      a.rgb=mix(lo.rgb*lo.a,hi.rgb*hi.a,fraction)/max(a.a,.00001);
    }
    float coverage=mix(a.a,inner.a,.31);
    float matte=smoothstep(.105,.685,coverage);
    float line=smoothstep(.012,.13,gradient+.23*abs(coverage-outer.a));
    float narrow=line*(4.*matte*(1.-matte));
    float halo=max(0.,outer.a-coverage)*smoothstep(.012,.18,outer.a);
    float grey=filmLuma(a.rgb);
    vec3 tint=spectral(age);
    vec3 lifted=a.rgb*1.036+vec3(.154,.136,.119)*sqrt(max(a.rgb,vec3(0.)))
        *(1.-smoothstep(.055,.55,grey));
    float print=mix(.35,.77,key);
    float silver=mix(.21,.42,key);
    vec3 trace=mix(lifted*(.77+.18*key),tint*(.126+grey*1.15),.46+.17*age);
    trace+=tint*(.039+.037*key);
    vec3 color=mix(trace,lifted,leader);
    color+=tint*(.51+.21*key)*narrow*(1.-.945*leader);
    float fill=matte*mix(print,1.,leader);
    float edge=(narrow*silver+halo*.29)*(1.-.925*leader);
    float alpha=clamp(fill+edge,0.,1.);
    color=mix(color,tint*(.91+.12*key),min(1.,edge/max(alpha,.0001))*(1.-matte));
    // Let feathers of a soft mask disappear into the surrounding air.
    vec2 m=min(local,1.-local)*crop.zw;
    float soft=smoothstep(.0,.007,min(m.x,m.y));
    gl_FragColor=vec4(color,alpha*opacity*soft);
    #include <colorspace_fragment>
  }`;

const reflectionFragment =
  sample +
  `
  uniform float age, key, leader, opacity, clock;
  uniform float waterline;
  void main(){
    float gap=coords.y-waterline;
    if(gap<-.003||gap>.48)discard;
    float fall=exp(-gap*9.8)*smoothstep(-.003,.003,gap);
    vec2 off=vec2(sin(coords.y*82.+clock*.44)*gap*.013,0.);
    vec4 image=exposure(coords+off,1.8+3.4*smoothstep(0.,.24,gap));
    float a=smoothstep(.015,.74,image.a);
    vec3 tint=spectral(age);
    vec3 pigment=mix(image.rgb,tint*(.11+filmLuma(image.rgb)),.64-.48*leader);
    pigment=mix(pigment,vec3(.039,.057,.077),.24+gap);
    gl_FragColor=vec4(pigment,a*fall*opacity*(.149+.14*key+.12*leader));
    #include <colorspace_fragment>
  }`;

const plateFragment =
  sample +
  `
  uniform float strength;
  void main(){
    vec2 edge=min(coords,1.-coords);
    float fade=smoothstep(.0,.4,edge.x)*smoothstep(.0,.24,edge.y);
    vec4 c=exposure(coords,1.32);
    // A second, softened copy of the performer on the backing plate makes a
    // dark rectangle on stage. Preserve the source surround where it is lit.
    float subject=smoothstep(.02,.32,max(c.a,exposure(coords,3.6).a));
    float grey=filmLuma(c.rgb);
    float support=fade*(1.-subject)*smoothstep(.001,.081,grey);
    vec3 dye=mix(c.rgb,vec3(grey),.52*(1.-strength));
    dye*=mix(vec3(.47,.541,.65),vec3(1.),strength);
    gl_FragColor=vec4(dye,strength*mix(support,1.,smoothstep(.69,1.,strength)));
    #include <colorspace_fragment>
  }`;

function material(uniforms, fragmentShader) {
  return new T.ShaderMaterial({
    vertexShader: vertex,
    fragmentShader,
    uniforms,
    depthTest: false,
    depthWrite: false,
    transparent: true,
    side: T.DoubleSide,
    forceSinglePass: true,
  });
}
function backdrop(geometry, shared) {
  const mat = material(
    shared,
    sample +
      `
    uniform float aspect,sourceAspect,strength,clock;
    void main(){
      vec2 d=coords-.5;
      vec2 uv=.5+d*vec2(min(1.,aspect/sourceAspect),min(1.,sourceAspect/aspect));
      vec3 layer=exposure(uv,6.7).rgb;
      float a=exp(-2.75*length((d-vec2(-.32,.091))*vec2(1.2,1.4)));
      float b=exp(-3.91*length((d-vec2(.351,.217))*vec2(1.,.88)));
      vec3 c=vec3(.003,.004,.009);
      c+=vec3(.007,.040,.066)*a+vec3(.084,.034,.010)*b;
      c+=layer*strength*.081;
      float pool=exp(-11.*abs(coords.y-.146))*exp(-4.5*d.x*d.x);
      c+=vec3(.012,.018,.018)*pool;
      c*=1.-1.19*dot(d,d);
      gl_FragColor=vec4(c,1.);
      #include <colorspace_fragment>
    }`,
  );
  mat.vertexShader = `
    varying vec2 coords;
    varying vec2 local;
    void main(){coords=uv;local=uv;gl_Position=vec4(position.xy*2.,.9999,1.);}`;
  const mesh = new T.Mesh(geometry, mat);
  mesh.frustumCulled = false;
  mesh.renderOrder = -10000;
  return mesh;
}

function quantile(series, k) {
  const sorted = [...series].sort((a, b) => a - b);
  return sorted[Math.floor((sorted.length - 1) * k)];
}

// One world-space coordinate system for every source frame. The camera uses a
// smoothed track for framing only. Neither the subject nor its mask is tracked
// back to center, so motion across the original image remains measurable here.
function trajectory(data) {
  const H = 6,
    W = (data.width / data.height) * H;
  const frameCount = data.frames.length;
  const dt = sec / Math.max(1, frameCount - 1);
  const boxes = data.frames.map((f, i) => {
    const x = clamp(f.x ?? 0.5, 0, 1),
      y = clamp(f.y ?? 0.5, 0, 1);
    const w = clamp(f.w ?? 1, 0.001, 1),
      h = clamp(f.h ?? 1, 0.001, 1);
    const extX = 0.036 + w * 0.037,
      extY = 0.036 + h * 0.037;
    const l = clamp(x - w * 0.5 - extX, 0, 1),
      r = clamp(x + w * 0.5 + extX, 0, 1);
    const b = clamp(1 - y - h * 0.5 - extY, 0, 1),
      t = clamp(1 - y + h * 0.5 + extY, 0, 1);
    return {
      x: (x - 0.5) * W,
      y: (0.5 - y) * H,
      w: w * W,
      h: h * H,
      time: i * dt,
      idx: i,
      bounds: [l, b, r, t],
      valid: h * w > 0.00045,
    };
  });
  const good = boxes.filter((p) => p.valid);
  const visible = good.length ? good : boxes;
  const unit = Math.max(
    0.7,
    quantile(
      visible.map((f) => Math.max(f.w * 0.719, f.h)),
      0.73,
    ),
  );
  const floor = clamp(
    quantile(
      visible.map((f) => f.y - 0.5 * f.h),
      0.071,
    ) -
      unit * 0.002,
    -0.51 * H,
    H * 0.5,
  );
  const depth = unit * 0.519;
  const z = (t) => (t - sec * 0.5) * depth;
  const radius = 1.35;
  const filtered = boxes.map((f) => {
    let x = 0,
      y = 0,
      w = 0,
      h = 0,
      total = 0;
    for (const q of visible) {
      const k = Math.exp(-((q.time - f.time) ** 2) / (radius * radius));
      const weight = k * Math.sqrt(Math.max(0.01, q.w * q.h));
      x += q.x * weight;
      y += q.y * weight;
      w += q.w * weight;
      h += q.h * weight;
      total += weight;
    }
    if (total < 1e-9) return { x: f.x, y: f.y, w: f.w, h: f.h };
    return { x: x / total, y: y / total, w: w / total, h: h / total };
  });
  const dx =
    filtered[Math.floor((frameCount - 1) * 0.84)].x -
    filtered[Math.floor((frameCount - 1) * 0.16)].x;
  const direction = dx < -0.28 * unit ? -1 : 1;
  function pose(t) {
    const time = clamp(t, 0, sec);
    const index = clamp(time / dt, 0, frameCount - 1);
    const a = Math.floor(index),
      b = Math.min(frameCount - 1, a + 1),
      u = index - a;
    const from = (array, key) => mix(array[a][key], array[b][key], u);
    return {
      time,
      index,
      a,
      b,
      fraction: u,
      position: V(from(boxes, 'x'), from(boxes, 'y'), z(time)),
      focus: V(from(filtered, 'x'), from(filtered, 'y'), z(time)),
      width: from(filtered, 'w'),
      height: from(filtered, 'h'),
    };
  }
  return { pose, boxes, dt, H, W, unit, floor, depth, direction, z };
}

function panel(scene, geometry, clock, pixel, hero = false) {
  const uniforms = {
    stillA: { value: null },
    stillB: { value: null },
    fraction: { value: 0 },
    crop: { value: new T.Vector4() },
    age: { value: 0 },
    key: { value: 0 },
    leader: { value: hero ? 1 : 0 },
    opacity: { value: 0 },
    waterline: { value: 0 },
    clock,
    pixel,
  };
  const mesh = new T.Mesh(geometry, material(uniforms, exposureFragment));
  const mirror = new T.Mesh(geometry, material(uniforms, reflectionFragment));
  scene.add(mesh, mirror);
  mesh.visible = mirror.visible = false;
  function layout(a, b, texA, texB, u, age, key, opacity, z, track, flip) {
    const l = Math.min(a.bounds[0], b.bounds[0]),
      bottom = Math.min(a.bounds[1], b.bounds[1]);
    const r = Math.max(a.bounds[2], b.bounds[2]),
      top = Math.max(a.bounds[3], b.bounds[3]);
    const width = track.W * (r - l),
      height = track.H * (top - bottom);
    const x = track.W * ((r + l) * 0.5 - 0.5);
    const y = track.H * ((top + bottom) * 0.5 - 0.5);
    mesh.position.set(x, y, z);
    mesh.scale.set(width, height, 1);
    mesh.visible = true;
    // Keep the two sides legible when looking back along the time axis.
    mesh.renderOrder = (flip ? -1 : 1) * a.idx * 2 + (hero ? (flip ? -1 : 1) : 0);
    uniforms.stillA.value = texA;
    uniforms.stillB.value = texB;
    uniforms.fraction.value = u;
    uniforms.crop.value.set(l, bottom, r - l, top - bottom);
    uniforms.key.value = key;
    uniforms.age.value = age;
    uniforms.opacity.value = opacity;
    uniforms.waterline.value = 0.5 + track.floor / track.H;
    const distance = y - height * 0.5 - track.floor;
    mirror.visible = distance < 0.34 * track.unit;
    if (mirror.visible) {
      mirror.position.set(x, 2 * track.floor - y, z);
      mirror.scale.set(width, -height, 1);
      mirror.renderOrder = mesh.renderOrder - 2048;
    }
  }
  function face(camera) {
    // Pivot around the exposure center. The framing never shifts the sampled
    // motion in X, Y or Z. At glancing angles keep enough of each print to read.
    const d = camera.position.clone().sub(mesh.position).normalize();
    const angle = Math.atan2(d.x, Math.abs(d.z));
    const bank = angle * (hero ? 0.41 : 0.27) * Math.sign(d.z);
    const tilt = -Math.asin(clamp(d.y, -1, 1)) * 0.21 * Math.sign(d.z);
    mesh.rotation.set(tilt, bank, 0, 'YXZ');
    mirror.rotation.set(-tilt, bank, 0, 'YXZ');
  }
  return { mesh, mirror, uniforms, layout, face };
}

export async function create({ renderer }) {
  const { data, textures, count } = await readSequence(renderer);
  const scene = new T.Scene(),
    camera = new T.PerspectiveCamera(33, 1, 0.024, 240);
  const geometry = new T.PlaneGeometry(1, 1);
  const clock = { value: 0 };
  const pixel = { value: new T.Vector2(1 / data.width, 1 / data.height) };
  const track = trajectory(data);
  const { pose, boxes, dt, unit, direction } = track;
  const live = panel(scene, geometry, clock, pixel, true);
  const layers = boxes.map(() => panel(scene, geometry, clock, pixel));
  const shared = {
    clock,
    aspect: { value: 1 },
    sourceAspect: { value: data.width / data.height },
    strength: { value: 0.4 },
    crop: { value: new T.Vector4(0, 0, 1, 1) },
    stillA: live.uniforms.stillA,
    stillB: live.uniforms.stillB,
    fraction: live.uniforms.fraction,
  };
  const surround = backdrop(geometry, shared);
  const plate = new T.Mesh(geometry, material(shared, plateFragment));
  plate.renderOrder = -9000;
  plate.scale.set(track.W, track.H, 1);
  scene.add(surround, plate);
  let history = 10,
    spacing = 0.4,
    dragging = false,
    pan = 0,
    tilt = 0,
    zoom = 1,
    customView = null;
  let depthScale = 1;
  const active = [];
  const up = V(0, 1, 0),
    target = V();
  function frame(t) {
    const p = pose(t);
    p.focus.z *= depthScale;
    p.position.z *= depthScale;
    return p;
  }

  function compose(t, p, start) {
    const u = clamp(t / 24, 0, 1);
    const angle = u * PI * 2;
    const span = p.time - start;
    const sweep = ease(span, 0, 4.8);
    const ratio = clamp(camera.aspect / 1.6, 0.44, 1);
    const yaw =
      pan -
      direction *
        ratio *
        (0.181 + 0.408 * sweep + 0.186 * sin(angle * 1.54 - 0.73) + 0.106 * sin(angle * 2.3));
    const elevation = clamp(
      0.067 + tilt + 0.141 * sin(angle - 0.39) + 0.171 * ease(t, 19.1, 24),
      -0.76,
      1.08,
    );
    const normal = V(sin(yaw) * cos(elevation), sin(elevation), cos(yaw) * cos(elevation));
    const right = V(cos(yaw), 0, -sin(yaw));
    const vertical = normal.clone().cross(right);
    const trail = frame(start);
    target.copy(p.focus).lerp(trail.focus, 0.36);
    target.y -= 0.044 * unit;
    const fov = 32.5 + 2.5 * cos(angle - 0.18);
    const frustumY = tan((fov * PI) / 360),
      frustumX = frustumY * camera.aspect;
    let distance = 0;
    // Fit the full tracking volume to the current aspect and orbit, with more
    // breathing room in front of the live subject than in the oldest exposure.
    for (let i = 0; i <= 10; i++) {
      const v = frame(mix(start, p.time, i / 10));
      const delta = v.focus.clone().sub(target);
      const padX = Math.max(0.19 * unit, v.width * 0.55);
      const padY = Math.max(0.27 * unit, v.height * 0.56);
      const x = Math.abs(delta.dot(right)) + padX;
      const y = Math.abs(delta.dot(vertical)) + padY;
      const fill = 0.975 - 0.128 * (i / 10);
      const fit = Math.max(x / (frustumX * fill), y / (frustumY * 0.87));
      distance = Math.max(distance, delta.dot(normal) + fit);
    }
    const sourceMinimum = Math.min(track.H * 0.76, unit * 1.073);
    distance = Math.max(distance, sourceMinimum / (frustumY * 1.66));
    camera.position.copy(target).addScaledVector(normal, distance * zoom);
    camera.up.copy(up);
    camera.fov = fov;
    camera.lookAt(target);
    customView?.(camera, t, frame, {
      history,
      spacing,
      start,
      end: p.time,
      target,
      unit,
      depth: track.depth * depthScale,
      aspect: camera.aspect,
    });
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
  }

  function render(t) {
    clock.value = t;
    const now = frame(t);
    const start = Math.max(0, now.time - history);
    compose(t, now, start);
    const flip = camera.getWorldDirection(V()).z > 0;
    for (const layer of active) layer.mesh.visible = layer.mirror.visible = false;
    active.length = 0;
    // Round shutter times to the nearest actual frame. An exposure's index
    // remains anchored to source time, even between frames or while reversing.
    const step = Math.max(dt, spacing);
    const interval = clamp(Math.round(Math.min(1.92, history * 0.27) / step), 1, 8);
    const first = Math.max(0, Math.floor(start / step));
    const last = Math.floor(now.time / step + 1e-6);
    for (let k = first; k <= last; k++) {
      const i = Math.round((k * step) / dt);
      if (i >= count || i >= now.index) continue;
      const f = boxes[i];
      if (!f.valid) continue;
      const age = now.time - f.time;
      if (age >= history) continue;
      const progress = age / history;
      const key = k % interval === 0 ? 1 : 0.045;
      const rising = ease(age, 0.032, Math.min(0.44, step * 1.11));
      const falling = 1 - ease(progress, 0.881, 1);
      const amount =
        rising * falling * (1 - 0.26 * progress) * clamp(Math.sqrt(step / 0.403), 0.48, 1);
      if (amount <= 0.001) continue;
      const layer = layers[i];
      layer.layout(
        f,
        f,
        textures[i],
        textures[i],
        0,
        progress,
        key,
        amount,
        track.z(f.time) * depthScale,
        track,
        flip,
      );
      layer.face(camera);
      layer.time = f.time;
      active.push(layer);
    }
    const a = boxes[now.a],
      b = boxes[now.b];
    live.layout(
      a,
      b,
      textures[now.a],
      textures[now.b],
      ease(now.fraction, 0.09, 0.91),
      0,
      1,
      1,
      now.position.z,
      track,
      flip,
    );
    live.face(camera);
    plate.visible = shared.strength.value > 0.001;
    if (plate.visible) {
      plate.quaternion.copy(live.mesh.quaternion);
      const offset = V(live.mesh.position.x, live.mesh.position.y, 0).applyQuaternion(
        plate.quaternion,
      );
      plate.position.copy(live.mesh.position).sub(offset);
    }
    renderer.render(scene, camera);
  }

  function resize(width, height) {
    shared.aspect.value = camera.aspect = width / height;
    camera.updateProjectionMatrix();
  }
  const dims = renderer.getDrawingBufferSize(new T.Vector2());
  resize(dims.x, dims.y);

  function control(key, value) {
    const v = Number(value);
    if (!Number.isFinite(v)) return;
    if (key === 'history') history = clamp(v, 0.5, 24);
    if (key === 'spacing') spacing = clamp(v, 0.08, 1.2);
    if (key === 'backdrop') shared.strength.value = clamp(v, 0, 1);
    if (key === 'depth') depthScale = clamp(v, 0.04, 2.4);
  }
  function pointer(kind, x, y, dx, dy) {
    if (kind === 'down') dragging = true;
    if (kind === 'up' || kind === 'cancel') dragging = false;
    if (kind === 'move' && dragging) {
      pan -= dx * PI * 1.37;
      tilt = clamp(tilt + dy * 2.1, -0.87, 0.87);
    }
    if (kind === 'wheel') zoom = clamp(zoom * Math.exp(0.082 * Math.sign(dy)), 0.59, 2.41);
  }
  function reset() {
    history = 10;
    spacing = 0.4;
    shared.strength.value = 0.4;
    dragging = false;
    pan = tilt = 0;
    zoom = depthScale = 1;
  }
  function dispose() {
    for (const map of textures) map.dispose();
    for (const obj of [live, ...layers]) {
      obj.mesh.material.dispose();
      obj.mirror.material.dispose();
    }
    geometry.dispose();
    plate.material.dispose();
    surround.material.dispose();
    scene.clear();
  }
  const art = {
    scene,
    camera,
    pose: frame,
    live,
    layers,
    active,
    plate,
    surround,
    track,
    duration: sec,
    sequence: data,
    textures,
    setView(fn) {
      customView = fn;
    },
  };
  return { render, resize, pointer, control, reset, dispose, art };
}
