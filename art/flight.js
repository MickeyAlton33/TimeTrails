// After the Turn. A score in four movements for recorded motion and a moving camera.
import * as T from 'three';
import { readSequence } from './trails.js';

const { sin, cos, PI, pow, exp } = Math;
const mix = T.MathUtils.lerp;
const clamp = (x) => T.MathUtils.clamp(x, 0, 1);
const step = (a, b, t) => {
  const u = clamp((t - a) / (b - a));
  return u * u * (3 - 2 * u);
};
const V = (x = 0, y = 0, z = 0) => new T.Vector3(x, y, z);
const uniform = (value) => ({ value });

// All layers are actual exposures. A continuous shutter is used only for the
// leading plane. Mip differences make the folds of the fabric catch the light.
const surface = `
varying vec2 filmUV;
uniform vec4 aperture;
void main(){
  filmUV=aperture.xy+uv*aperture.zw;
  gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);
}`;
const silver = `
varying vec2 filmUV;
uniform sampler2D frameA,frameB;
uniform vec3 dye;
uniform float gain,lead,blend,lens,printMode;
void main(){
  vec2 uv=filmUV;
  vec2 rim=min(uv,1.-uv);
  vec4 a=textureLod(frameA,uv,lens);
  vec4 b=textureLod(frameA,uv,lens+1.6);
  vec4 c=textureLod(frameA,uv,lens+3.1);
  if(blend>.0001){
    a=mix(a,textureLod(frameB,uv,lens),blend);
    b=mix(b,textureLod(frameB,uv,lens+1.6),blend);
    c=mix(c,textureLod(frameB,uv,lens+3.1),blend);
  }
  vec3 rgb=max(vec3(0.),a.rgb-.001);
  float y=dot(rgb,vec3(.28,.6,.12));
  float mid=dot(b.rgb,vec3(.28,.6,.12));
  float density=smoothstep(.022,.88,a.a);
  float silver=pow(y,.74);
  float edge=abs(a.a-b.a)*.57+abs(a.a-c.a)*.078+abs(y-mid)*.31;
  vec3 tone=mix(dye*(silver*1.15+.011),pow(rgb,vec3(.88))*vec3(1.15,1.05,1.04),lead);
  vec3 color=tone*density+dye*(.39-.29*lead)*edge;
  if(printMode>.5){
    color=mix(silver*dye,rgb,lead)*1.28+edge*dye*.07;
  }else{
    color*=smoothstep(.0,.025,min(rim.x,rim.y));
  }
  gl_FragColor=vec4(color*gain,1.);
}`;

const finish = `
varying vec2 p;
uniform sampler2D printTex;
uniform float time,aspect,fade,heat,water;
float hash(vec2 p){vec3 p3=fract(vec3(p.xyx)*.1031);p3+=dot(p3,p3.yzx+33.33);return fract((p3.x+p3.y)*p3.z);}
vec3 develop(vec3 x){
  vec3 z=max(vec3(0.),x-.0011);
  return clamp((z*(2.51*z+.03))/(z*(2.43*z+.59)+.14),0.,1.);
}
void main(){
  vec2 d=p-.5;
  vec2 field=d*vec2(aspect,1.);
  float grain=hash(gl_FragCoord.xy+fract(time*vec2(3.21,1.79))*301.);
  vec2 uv=p;
  vec2 drift=d*.0019*dot(d,d);
  vec3 image=textureLod(printTex,uv,0.).rgb;
  image.r=textureLod(printTex,uv-drift,0.).r;
  image.b=textureLod(printTex,uv+drift,0.).b;
  vec3 glare=textureLod(printTex,uv,2.5).rgb*.065+
    textureLod(printTex,uv,4.4).rgb*.17+textureLod(printTex,uv,6.55).rgb*.31;
  float axis=.139;
  if(uv.y<axis && water>.01){
    float z=axis-uv.y;
    vec2 ref=vec2(p.x+.0018*sin(uv.y*511.+sin(time)+p.x*2.1),axis+z*.91);
    image+=textureLod(printTex,ref,2.1+z*19.).rgb*water*.27*exp(-18.*z);
  }
  vec3 smoke=vec3(.004,.005,.011);
  smoke+=vec3(.011,.027,.043)*exp(-2.8*length(field+vec2(.49,-.05)));
  smoke+=vec3(.038,.010,.002)*exp(-3.1*length(field-vec2(.49,.14)));
  smoke+=vec3(.006,.008,.012)*water*exp(-18.*abs(p.y-axis));
  float halo=exp(-4.*length(field-vec2(.03,.09)));
  smoke+=vec3(.049,.027,.009)*halo*heat;
  float vignette=clamp(1.0-dot(d,d)*1.43,.22,1.);
  vec3 ink=develop((image+glare+smoke)*vignette);
  ink=pow(ink,vec3(.454545));
  ink+=(grain-.5)*.025;
  gl_FragColor=vec4(clamp(ink,0.,1.)*fade,1.);
}`;

const hues = [0x48d9e3, 0x5d84ff, 0xda7dca, 0xff6253, 0xffb45b, 0xffedb7].map(
  (c) => new T.Color(c),
);
function color(u) {
  const n = clamp(u) * (hues.length - 1);
  const i = Math.min(hues.length - 2, Math.floor(n));
  return hues[i].clone().lerp(hues[i + 1], n - i);
}

function measure(reel) {
  const valid = reel.data.frames.filter((p) => p.h * p.w > 0.0005);
  const median = (key) =>
    valid.map((f) => f[key]).sort((a, b) => a - b)[Math.floor(valid.length / 2)];
  reel.height = 1 / Math.max(0.23, median('h') || 0.76);
  reel.width = (reel.height * reel.data.width) / reel.data.height;
  reel.center = [median('x') || 0.5, 1 - (median('y') || 0.5)];
  return reel;
}

export async function create({ renderer, privateData = {} }) {
  const source = measure(await readSequence(renderer));
  const portrait = privateData.portrait
    ? measure(await readSequence(renderer, '/private/portrait/'))
    : null;
  const crossing = privateData.crossing
    ? measure(await readSequence(renderer, '/private/crossing/'))
    : null;
  const scene = new T.Scene();
  const camera = new T.PerspectiveCamera(31, 1, 0.012, 80);
  const quad = new T.PlaneGeometry(1, 1);
  const target = new T.WebGLRenderTarget(32, 32, {
    type: renderer.extensions.has('EXT_color_buffer_float') ? T.HalfFloatType : T.UnsignedByteType,
    generateMipmaps: true,
    minFilter: T.LinearMipmapLinearFilter,
    depthBuffer: false,
  });
  const screen = new T.Scene();
  const eye = new T.OrthographicCamera(-1, 1, 1, -1, 0.01, 10);
  eye.position.z = 1;
  const fx = {
    printTex: uniform(target.texture),
    time: uniform(0),
    aspect: uniform(1),
    heat: uniform(0),
    fade: uniform(1),
    water: uniform(0),
  };
  const post = new T.Mesh(
    quad,
    new T.ShaderMaterial({
      uniforms: fx,
      depthTest: false,
      depthWrite: false,
      vertexShader: `varying vec2 p;void main(){p=uv;gl_Position=vec4(position.xy*2.,0.,1.);}`,
      fragmentShader: finish,
    }),
  );
  screen.add(post);
  const plates = [];
  let used = 0;
  function plate() {
    const uniforms = {
      frameA: uniform(null),
      frameB: uniform(null),
      aperture: uniform(new T.Vector4()),
      dye: uniform(new T.Color()),
      gain: uniform(1),
      lead: uniform(0),
      blend: uniform(0),
      lens: uniform(0),
      printMode: uniform(0),
    };
    const mesh = new T.Mesh(
      quad,
      new T.ShaderMaterial({
        uniforms,
        vertexShader: surface,
        fragmentShader: silver,
        transparent: true,
        blending: T.AdditiveBlending,
        depthWrite: false,
        depthTest: false,
        side: T.DoubleSide,
        forceSinglePass: true,
      }),
    );
    scene.add(mesh);
    return mesh;
  }

  function expose(
    reel,
    u,
    center,
    height,
    tint,
    gain,
    lead = 0,
    roll = 0,
    whole = false,
    bank = 0,
    focus = 0,
  ) {
    if (gain < 0.0005) return;
    const mesh = plates[used] ?? (plates[used] = plate());
    used++;
    const uniforms = mesh.material.uniforms;
    const x = clamp(u) * (reel.count - 1);
    const i = Math.floor(x),
      j = Math.min(i + 1, reel.count - 1);
    const a = reel.data.frames[i],
      b = reel.data.frames[j];
    const cross = x - i;
    const crop = whole
      ? [0, 0, 1, 1]
      : [
          clamp(Math.min(a.x - a.w / 2, b.x - b.w / 2) - 0.032),
          clamp(1 - Math.max(a.y + a.h / 2, b.y + b.h / 2) - 0.032),
          clamp(Math.max(a.x + a.w / 2, b.x + b.w / 2) + 0.032),
          clamp(1 - Math.min(a.y - a.h / 2, b.y - b.h / 2) + 0.032),
        ];
    const [l, bot, r, top] = crop;
    const cx = whole ? 0.5 : reel.center[0],
      cy = whole ? 0.5 : reel.center[1];
    const h = whole ? height : reel.height * height;
    const w = (h * reel.data.width) / reel.data.height;
    mesh.visible = true;
    mesh.scale.set((r - l) * w, (top - bot) * h, 1);
    mesh.quaternion.copy(camera.quaternion);
    mesh.rotateZ(roll);
    mesh.rotateY(bank);
    mesh.position
      .copy(center)
      .add(
        V(((l + r) / 2 - cx) * w, ((bot + top) / 2 - cy) * h, 0).applyQuaternion(mesh.quaternion),
      );
    uniforms.frameA.value = reel.textures[i];
    uniforms.frameB.value = reel.textures[j];
    uniforms.aperture.value.set(l, bot, r - l, top - bot);
    uniforms.blend.value = cross;
    uniforms.dye.value.copy(tint);
    uniforms.gain.value = gain;
    uniforms.lead.value = lead;
    uniforms.printMode.value = whole ? 1 : 0;
    const pixels =
      (h * target.height) /
      (2 * camera.position.distanceTo(center) * Math.tan((camera.fov * PI) / 360));
    uniforms.lens.value = T.MathUtils.clamp(
      Math.log2(reel.data.height / Math.max(32, pixels)) - 0.55 + focus,
      0,
      4.8,
    );
  }

  function filmPlane(x, y, z) {
    return V(x, y, 0)
      .multiplyScalar(z * 2 * Math.tan((camera.fov * PI) / 360))
      .add(V(0, 0, -z))
      .applyQuaternion(camera.quaternion)
      .add(camera.position);
  }
  function insert(reel, phase, alpha, portraitMode) {
    const level = 2 * Math.tan((camera.fov * PI) / 360);
    const aspect = reel.data.width / reel.data.height;
    const width = camera.aspect;
    const height = portraitMode
      ? Math.max(1, width / aspect) * 1.045
      : Math.min(1, width / aspect) * 0.964;
    const n = portraitMode ? 9 : 24;
    const strength = portraitMode ? 0.14 : 0.204;
    const reach = portraitMode ? 0.34 : 0.86;
    const s = phase * (1 + reach * 0.14);
    for (let i = n; i >= 0; i--) {
      const lag = (i / n) * reach;
      const u = s - lag;
      if (u < 0 || u > 1.06) continue;
      const isLive = i === 0;
      const levelOut = 1 - step(1, 1.055, u);
      const density =
        (isLive ? 1.02 : strength * (1 - (0.67 * i) / n) * (i % 4 === 0 ? 1.85 : 0.72)) *
        alpha *
        levelOut;
      const displacement = portraitMode ? -0.48 * lag * step(0.12, 0.83, phase) : 0;
      const mark = filmPlane(displacement, 0, 1);
      expose(
        reel,
        u,
        mark,
        height * level * (portraitMode ? 1 + 0.14 * lag : 1),
        color(1 - i / n),
        density,
        isLive ? 0.955 : 0.04,
        0,
        portraitMode,
        0,
        isLive ? 0 : (i / n) * 1.1,
      );
    }
  }
  // Fine dust follows the focus pull. Its positions are fixed for repeatable scrubbing.
  let state = 12345;
  const random = () => (state = (Math.imul(state, 1664525) + 1013904223) >>> 0) / 4294967296;
  const dustGeometry = new T.BufferGeometry();
  const dots = new Float32Array(3900 * 3);
  for (let i = 0; i < dots.length; i += 3) {
    dots[i] = (random() - 0.5) * 13;
    dots[i + 1] = (random() - 0.5) * 6;
    dots[i + 2] = (random() - 0.5) * 12;
  }
  dustGeometry.setAttribute('position', new T.BufferAttribute(dots, 3));
  const specks = new T.Points(
    dustGeometry,
    new T.ShaderMaterial({
      transparent: true,
      blending: T.AdditiveBlending,
      depthWrite: false,
      depthTest: false,
      uniforms: { clock: fx.time, ratio: uniform(1) },
      vertexShader: `
    varying float w;uniform float clock,ratio;
    void main(){
      float seed=sin(position.x*73.+position.y*14.);
      vec3 q=position+vec3(.12*sin(clock*.45+position.y),.13*sin(clock*.24+position.z),0.);
      vec4 view=modelViewMatrix*vec4(q,1.);
      float k=clamp(3./max(1.,-view.z),.5,3.);
      gl_PointSize=ratio*(.8+1.7*pow(abs(seed),12.))*k;
      gl_Position=projectionMatrix*view;
      w=(.014+.052*pow(abs(seed),14.))*smoothstep(.15,1.,-view.z)*(.6+.4*sin(clock*.77+position.z*3.));
    }`,
      fragmentShader: `
    varying float w;
    void main(){
      float z=max(0.,1.-2.*length(gl_PointCoord-.5));
      gl_FragColor=vec4(vec3(1.,.74,.51)*w*z,1.);
    }`,
    }),
  );
  scene.add(specks);

  function render(t) {
    used = 0;
    const beginning = portrait ? step(6.6, 9.8, t) : 1;
    const line = step(portrait ? 6 : 0, 24.6, t);
    const leap = crossing ? step(22.35, 24.8, t) * (1 - step(33.8, 36.3, t)) : 0;
    const spiral = step(24, 37, t);
    const finale = step(50.6, 57.3, t);
    const bowed = step(53.1, 59.6, t);
    const travel = mix(line, 0.18 + 0.82 * step(32, 52.1, t), spiral);
    const lead = 0.006 + 0.972 * travel + 0.022 * bowed;
    const poseRadius = 0.12 + 2.06 * step(32.6, 47, t) * (1 - 0.81 * finale);
    const azimuth = -0.74 + step(7, 23, t) * 1.47 + spiral * (t - 28) * 0.187;
    function path(u) {
      const a = 2 * PI * (u * 0.914 - 0.23) - 0.75;
      const x = (u - 0.5) * 5.6,
        y = 0.42 * sin(PI * (u - 0.15)) - 0.13;
      const flat = V(x, y, (u - 0.5) * 2.65);
      const helix = V(
        poseRadius * cos(a),
        (0.5 - u) * 1.7 + 0.23 * sin(2 * a),
        poseRadius * sin(a),
      );
      return flat.lerp(helix, spiral);
    }
    const first = path(lead);
    const aim = first
      .clone()
      .lerp(path(0.39 * lead), 0.78 * line * (1 - spiral))
      .lerp(V(), spiral * (1 - finale));
    const pull = step(9, 24, t);
    const ratio = Math.max(1, 1.52 / camera.aspect);
    const safety = step(40, 47, t) * (1 - step(51, 56, t));
    aim.y -= 0.38 * safety;
    const dist =
      4.07 * safety +
      mix(2.31 + pull * 4.76, 4.66 + step(34, 48, t) * 2.98, spiral) * (1 - finale * 0.69) * ratio;
    const pitch = 0.12 * sin(0.22 * t) + spiral * (0.22 + 0.59 * step(39, 49, t)) * (1 - finale);
    const yaw = mix(-0.18 + 0.55 * line, azimuth, spiral);
    camera.position
      .copy(aim)
      .add(V(sin(yaw) * cos(pitch), sin(pitch), cos(yaw) * cos(pitch)).multiplyScalar(dist));
    camera.up.set(0, 1, 0);
    camera.lookAt(aim);
    camera.rotateZ(0.038 * sin(0.24 * t) + 0.13 * spiral * sin(t * 0.41) * (1 - finale));
    camera.updateMatrixWorld();
    fx.time.value = t;
    fx.heat.value = 0.9 * step(11, 21, t) * (1 - step(23, 26, t)) + spiral * 0.72;
    fx.fade.value = step(0, 1.4, t) * (1 - step(57, 60, t));
    fx.water.value = beginning * (1 - leap) * (1 - 0.95 * spiral);
    const light = beginning * (1 - leap);
    const history = mix(0.39, 0.98, step(12, 23, t)) * (1 - 0.99 * finale);
    const count = Math.min(94, source.count);
    for (let k = 0; k < count; k++) {
      const u = Math.round(((source.count - 1) * k) / (count - 1)) / (source.count - 1);
      const lag = lead - u;
      if (lag < 0 || lag >= history) continue;
      const age = lag / history;
      const glow = step(0, 0.029, lag) * (1 - step(0.83, 1, age)) * (1 - 0.58 * age);
      const accent = k % 7 === 0;
      const intensity = glow * (accent ? 0.41 : 0.108) * light * (1 - 0.77 * finale);
      const dye = color(0.93 - 0.98 * age + 0.055 * sin(t * 0.51 + age * 2));
      expose(
        source,
        u,
        path(u),
        1,
        dye,
        intensity,
        0.09,
        0.09 * spiral * sin(u * 4 * PI + t * 0.12),
        false,
        -0.24 * cos(3 * u + t * 0.13),
        0.76 * age,
      );
    }
    expose(source, lead, first, 1, color(0.92), light * 1.28, 0.9);
    if (portrait && beginning < 1) insert(portrait, clamp(t / 10.1), 1 - beginning, true);
    if (crossing && leap > 0) insert(crossing, clamp((t - 22.65) / 13.8), leap, false);
    for (let i = used; i < plates.length; i++) plates[i].visible = false;
    specks.rotation.y = t * 0.015;
    const previous = renderer.getRenderTarget();
    renderer.setRenderTarget(target);
    renderer.render(scene, camera);
    renderer.setRenderTarget(previous);
    renderer.render(screen, eye);
  }
  function resize(w, h) {
    camera.aspect = fx.aspect.value = w / h;
    camera.updateProjectionMatrix();
    const dims = renderer.getDrawingBufferSize(new T.Vector2());
    target.setSize(dims.x, dims.y);
    specks.material.uniforms.ratio.value = dims.y / 930;
  }
  function dispose() {
    for (const reel of [source, portrait, crossing]) reel?.textures.forEach((map) => map.dispose());
    plates.forEach((p) => p.material.dispose());
    quad.dispose();
    target.dispose();
    post.material.dispose();
    specks.material.dispose();
    dustGeometry.dispose();
  }
  return { render, resize, dispose };
}
