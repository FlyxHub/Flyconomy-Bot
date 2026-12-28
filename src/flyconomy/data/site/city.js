// The city behind every page: one tower per member, as tall as their net
// worth, with yours in gold. Loads before app.js, which tells it who lives
// there and which page is open. Plain WebGL2, so there is nothing to download.
//
// The camera only ever slides, and never turns, so towers stay upright and the
// shore stays level. That is also what lets the water be the picture flipped.
"use strict";

const CITY = (() => {
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const LENS = 3.2, SPACING = 5.6;
  // How far back, how high, and how far down the picture the shore sits.
  const SHOTS = {
    home: { back: 66, up: 6, shore: .86, side: .22 },
    page: { back: 150, up: 13, shore: .34, side: .24 },
    game: { back: 128, up: 10, shore: .31, side: .28 },
  };

  const COMMON = `#version 300 es
precision highp float;
uniform vec2 uSize; uniform float uTime, uHorizon, uGlowX;
float hash(vec2 p) { vec3 q = fract(vec3(p.xyx) * .1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
// The sky at a point on screen. Buildings fade into this same colour.
vec3 sky(vec2 at) {
  // Squeezed to fit, so a low strip of sky still goes from dusk to night.
  float h = (at.y - uHorizon) * 1.43 / (1. - uHorizon), x = (at.x - uGlowX) * .55;
  vec3 c = mix(vec3(.50, .24, .66), vec3(.27, .13, .54), smoothstep(0., .42, h));
  c = mix(c, vec3(.125, .068, .30), smoothstep(.25, 1., h));
  c = mix(c, vec3(.075, .044, .185), smoothstep(.8, 1.7, h));
  float sun = exp(-x * x * 1.6);
  c += vec3(.46, .25, -.10) * sun * exp(-max(h, 0.) * 6.5) * .9;
  c += vec3(.16, .05, .10) * sun * exp(-max(h, 0.) * 2.2);
  return c;
}`;

  const TOWER_VS = COMMON + `
layout(location=0) in vec3 aCorner; layout(location=1) in vec3 aNormal;
layout(location=2) in vec3 iAt; layout(location=3) in vec3 iBox; layout(location=4) in vec4 iInfo;
uniform vec3 uEye; uniform vec2 uLens, uShift; uniform float uGrow;
out vec3 vWorld, vLocal, vNormal; flat out vec3 vBox; flat out vec4 vInfo; out float vFar;
void main() {
  float wait = min(.55, abs(iAt.x - uGlowX * 30.) * .006 - iAt.z * .0022), g = clamp((uGrow - wait) / .45, 0., 1.);
  g = 1. - pow(1. - g, 4.);
  vec3 p = vec3(iAt.x + aCorner.x * iBox.x, (iAt.y + aCorner.y * iBox.y) * g, iAt.z + aCorner.z * iBox.z), v = p - uEye;
  vWorld = p; vLocal = aCorner; vNormal = aNormal; vBox = iBox; vInfo = iInfo; vFar = -v.z;
  gl_Position = vec4(uLens.x * v.x - uShift.x * v.z, uLens.y * v.y - uShift.y * v.z, (-v.z * 1.004 - 2.), -v.z);
}`;

  // iInfo is a seed, the kind (0 town, 1 member, 2 you), the share of windows
  // lit, and where this box starts, so windows line up across a tower's steps.
  const TOWER_FS = COMMON + `
in vec3 vWorld, vLocal, vNormal; flat in vec3 vBox; flat in vec4 vInfo; in float vFar;
uniform vec3 uEye; uniform float uLights; uniform vec4 uWave; out vec4 colour;
void main() {
  vec2 at = gl_FragCoord.xy / uSize * 2. - 1.; at.x *= uSize.x / uSize.y;
  float seed = vInfo.x, kind = vInfo.y, member = step(.5, kind), mine = step(1.5, kind), tall = clamp(vWorld.y / 24., 0., 1.);
  vec3 body = mix(vec3(.085, .050, .225), vec3(.125, .078, .32), fract(seed * 7.7));
  body = mix(body, mix(vec3(.115, .066, .27), vec3(.27, .165, .52), tall), member);
  body = mix(body, mix(vec3(.30, .17, .10), vec3(.93, .66, .24), smoothstep(0., .8, tall)), mine);
  float roof = step(.5, vNormal.y), side = abs(vNormal.x);
  float wide = mix(vBox.x, vBox.z, side), along = mix(vLocal.x, vLocal.z, side) + .5;
  // Light comes from the glow on the horizon, so a wall is lit by which way it faces it.
  float faces = side * step(0., vNormal.x * (uGlowX * 30. - vWorld.x));
  body *= mix(1., .62, side * (1. - faces));
  body += faces * vec3(.17, .085, .13) * (.5 + tall) + roof * vec3(.10, .06, .17);
  body += vec3(.20, .11, .05) * exp(-vWorld.y * .9) * (1. - roof);

  vec2 grid = vec2(max(2., floor(wide / mix(.46, .34, member))), 1. / mix(.6, .5, member));
  vec2 uv = vec2(along * grid.x, vWorld.y * grid.y), cell = floor(uv), in_ = fract(uv), w = fwidth(uv);
  float key = hash(cell + seed * 91.7 + side * 17.), turn = uTime * .035 + hash(cell.yx + seed * 13.) * 9., k = floor(turn);
  float was = step(1. - vInfo.z, hash(cell + seed * 41. + (k - 1.) * 3.7)), is = step(1. - vInfo.z, hash(cell + seed * 41. + k * 3.7));
  float lit = mix(was, is, smoothstep(0., .05, fract(turn))) * step(key, uLights * 1.02);
  lit = max(lit, step(.94, hash(vec2(cell.y, seed * 57.))) * uLights * .7 * member);
  float ring = 0.;
  if (uWave.z >= 0.) {
    float d = distance(vWorld.xz, uWave.xy) + vWorld.y * .5;
    ring = exp(-pow((d - uWave.z * 34.) / 6., 2.)) * exp(-uWave.z * .55) * (1. - smoothstep(uWave.w * .7, uWave.w, d));
    lit = max(lit, ring * step(.25, key));
  }
  vec2 pane = smoothstep(vec2(.16, .2) - w, vec2(.16, .2) + w, in_) * (1. - smoothstep(vec2(.84, .8) - w, vec2(.84, .8) + w, in_));
  float near = 1. - smoothstep(.35, .95, max(w.x, w.y)), glass = mix(vInfo.z * .26 * uLights + ring * .2, pane.x * pane.y * lit, near);
  vec3 lamp = mix(vec3(1., .74, .36), vec3(1., .90, .70), hash(cell + 5.1));
  lamp = mix(lamp, vec3(.72, .56, 1.), step(.86, hash(cell + 9.3)) * (1. - mine));
  lamp *= mix(.42, 1.06, hash(cell + seed * 23.)); lamp = mix(lamp, vec3(1., .78, .30), clamp(ring * 1.5, 0., 1.));
  vec3 c = mix(body, lamp * mix(.92, 1.08, member), glass * (1. - roof) * mix(.88, 1., member));
  c += vec3(1., .72, .28) * ring * .22;
  // A hairline of light down each corner, which is what reads as glass.
  float edge = 1. - smoothstep(0., 1.4, min(along, 1. - along) / fwidth(along));
  c += edge * member * (1. - roof) * mix(vec3(.16, .11, .26), vec3(.30, .20, .06), mine);
  c = mix(c, sky(at), clamp(1. - exp(-(vFar - uEye.z - 12.) * .0125), 0., 1.) * (1. - member * .5));
  colour = vec4(c, 1.);
}`;

  // Lamps along the shore, traffic behind them, and the lights on the roofs.
  const DOT_VS = COMMON + `
layout(location=0) in vec4 aAt; layout(location=1) in vec4 aHow;
uniform vec3 uEye; uniform vec2 uLens, uShift; uniform float uGrow, uRatio; out vec3 vColour;
void main() {
  vec3 p = aAt.xyz; float kind = aHow.x, on = smoothstep(.55, .9, uGrow);
  vColour = vec3(1., .80, .48);
  if (kind > .5 && kind < 1.5) { p.x = mod(aAt.x + uTime * aAt.w + 130., 260.) - 130.; vColour = aAt.w > 0. ? vec3(1., .86, .62) : vec3(1., .30, .38); }
  if (kind > 1.5) { on *= pow(max(0., sin(uTime * 1.6 + aHow.z * 40.)), 6.); vColour = vec3(1., .36, .42); }
  vec3 v = p - uEye;
  gl_Position = vec4(uLens.x * v.x - uShift.x * v.z, uLens.y * v.y - uShift.y * v.z, (-v.z * 1.004 - 2.), -v.z);
  gl_PointSize = aHow.y * uRatio * 70. / -v.z; vColour *= on;
}`;
  const DOT_FS = `#version 300 es
precision highp float; in vec3 vColour; out vec4 colour;
void main() { float d = length(gl_PointCoord - .5) * 2.; colour = vec4(vColour * pow(max(0., 1. - d), 1.6), 0.); }`;

  const FULL_VS = `#version 300 es
void main() { gl_Position = vec4(vec2(gl_VertexID == 1 ? 3. : -1., gl_VertexID == 2 ? 3. : -1.), 0., 1.); }`;
  const FULL_FS = COMMON + `
uniform sampler2D uCity; uniform float uShore; out vec4 colour;
float noise(vec2 p) { vec2 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f); return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y); }
vec3 heavens(vec2 uv, bool stars) {
  vec2 at = uv * 2. - 1.; at.x *= uSize.x / uSize.y;
  vec3 c = sky(at); float h = at.y - uHorizon;
  c = mix(c, vec3(.13, .065, .22), smoothstep(.02, -.16, h));
  float drift = noise(vec2(at.x * 1.3 + uTime * .012, h * 7.)) * .6 + noise(vec2(at.x * 3.1 + uTime * .02, h * 15.)) * .4;
  c += vec3(.20, .10, .20) * smoothstep(.5, .85, drift) * smoothstep(.04, .25, h) * (1. - smoothstep(.5, 1.05, h)) * .55;
  if (!stars) return c;
  vec2 grid = uv * uSize / uSize.y * 72., cell = floor(grid); float bright = hash(cell + 11.);
  float star = step(.965, hash(cell)) * smoothstep(.3, 1., h) * (1. - smoothstep(.0, .05 + .07 * bright, length(fract(grid) - vec2(.3 + .4 * hash(cell + 2.), .3 + .4 * bright))));
  return c + star * (.6 + .4 * bright) * (.7 + .3 * sin(uTime * (.6 + hash(cell + 3.) * 1.6) + hash(cell + 7.) * 6.3)) * vec3(.85, .8, 1.);
}
void main() {
  vec2 uv = gl_FragCoord.xy / uSize; vec3 c;
  if (uv.y > uShore) {
    vec4 t = textureLod(uCity, uv, 0.);
    c = t.a > .99 ? t.rgb : heavens(uv, true) * (1. - t.a) + t.rgb;
    c += textureLod(uCity, uv, 3.5).rgb * .10 + textureLod(uCity, uv, 5.).rgb * .13;
  } else {
    float deep = (uShore - uv.y) / uShore, far = 1. / (deep * 9. + .35), ratio = uSize.x / uSize.y;
    vec2 p = vec2(uv.x * ratio * 5. * far + 3., far * 26.);
    float a = noise(p * vec2(2.2, 1.) + vec2(uTime * .22, uTime * .8)) - .5, b = noise(p * vec2(5., 2.3) - vec2(uTime * .3, -uTime * 1.1)) - .5;
    vec2 off = vec2(a * .012 + b * .006, (a + b) * .05) * (.25 + deep * 1.5);
    vec4 sum = vec4(0.); vec2 up = vec2(uv.x, uShore + (uShore - uv.y) * 1.9) + off;
    for (int i = 0; i < 5; i++) { float s = float(i) - 2.; sum += textureLod(uCity, up + off * s * .3 + vec2(0., s * .007 * (.4 + deep * 2.)), 1.5) / 5.; }
    c = mix((heavens(up, false) * (1. - sum.a) + sum.rgb) * vec3(.80, .74, .88), vec3(.082, .050, .188), smoothstep(.1, 1., deep) * .8);
    c += vec3(.5, .4, .8) * smoothstep(.30, .5, b + a * .5) * .05 * (1. - deep);
  }
  colour = vec4(c + (hash(gl_FragCoord.xy + fract(uTime)) - .5) / 128., 1.);
}`;

  let gl, box, canvas, programs, towers, dots, target, people = [], town = [], folk = [], mineId = null, shot = "home", began = 0, last = 0, wave = null, over = null, running = false;
  const cam = { back: 0, up: 0, shore: 0, side: 0, x: 0 }, mouse = { x: 0, px: 0 }, tags = {};
  let high = 680, who = null, quality = 1, slow = 0, busy = true;

  function build(vs, fs) {
    const program = gl.createProgram();
    for (const [type, text] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
      const s = gl.createShader(type);
      gl.shaderSource(s, text); gl.compileShader(s); gl.attachShader(program, s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    const at = {};
    for (let i = 0; i < gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS); i++) { const { name } = gl.getActiveUniform(program, i); at[name] = gl.getUniformLocation(program, name); }
    return { program, at };
  }
  // The same numbers every visit, so the town keeps its shape.
  const dice = seed => () => { seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  const seedOf = id => [...String(id)].reduce((s, c) => Math.imul(s ^ c.charCodeAt(0), 16777619) >>> 0, 2166136261);

  function layTown() {
    const r = dice(11), out = [];
    const put = (x, z, w, h, d, lit) => {
      const seed = r();
      out.push([x, 0, z, w, h, d, seed, 0, lit, 0]);
      if (h > 7 && r() < .55) out.push([x, h, z, w * .6, h * (.12 + r() * .16), d * .6, seed, 0, lit, 0]);
    };
    for (let x = -220; x < 220; x += 2.6 + r() * 1.6) put(x, -3 - r() * 2, 2 + r() * 1.3, 1.1 + r() * 1.9, 2, .34);
    for (const [z, step, low, high, lit] of [[-15, 3.4, 3, 6, .3], [-22, 3.8, 4, 9, .28], [-32, 4.4, 5, 11, .26], [-46, 5, 6, 14, .24], [-64, 6, 8, 17, .22], [-90, 7.5, 10, 21, .2], [-125, 9, 12, 25, .2]]) {
      const reach = 220 - z * .9;
      for (let x = -reach; x < reach; x += step * (.75 + r() * .6)) {
        const rise = .5 + .5 * Math.sin(x * .047 + z * .3) * Math.sin(x * .021 + z);
        put(x, z - r() * 5, step * (.62 + r() * .3), low + (high - low) * (rise * .7 + r() * r() * .75), 3 + r() * 3, lit);
      }
    }
    return out;
  }

  // Everyone gets a plot by their id, with you in the middle, and keeps it.
  function settle(rows, me) {
    mineId = me;
    const others = rows.filter(r => r.id !== me).sort((a, b) => seedOf(a.id) - seedOf(b.id)), mine = rows.find(r => r.id === me);
    const half = Math.ceil(others.length / 2), line = mine ? [...others.slice(0, half), mine, ...others.slice(half)] : others, mid = mine ? half : (line.length - 1) / 2;
    const most = Math.max(1, ...rows.map(r => r.amount)), old = new Map(folk.map(f => [f.id, f]));
    folk = line.map((r, i) => {
      const n = dice(seedOf(r.id)), w = 3.1 + n() * 1, f = {
        id: r.id, name: r.name, amount: r.amount, seed: n(), x: (i - mid) * SPACING + (r.id === me ? 0 : (n() - .5) * 1.1), z: -8.4 - n() * 2.6, w, d: 3 + n(), style: Math.floor(n() * 3),
        want: 3.8 + 16 * Math.sqrt(Math.max(0, r.amount) / most), mine: r.id === me,
      };
      f.high = old.get(r.id)?.high ?? f.want;
      return f;
    });
    raise();
  }
  function raise() {
    if (!gl) return;
    people = folk.flatMap(f => {
      const { x, z, w, d, seed, high: h, mine } = f, kind = mine ? 2 : 1, lit = mine ? .72 : .5, part = (from, to, size) => [x, h * from, z, w * size, h * (to - from), d * size, seed, kind, lit, 0];
      return f.style === 0 ? [part(0, .7, 1), part(.7, .9, .74), part(.9, 1, .46), part(1, 1.13, .05)]
        : f.style === 1 ? [part(0, .94, 1), part(.94, 1, .7)] : [part(0, .55, 1), part(.55, .84, .82), part(.84, 1, .6), part(1, 1.08, .06)];
    });
    gl.bindBuffer(gl.ARRAY_BUFFER, towers.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([...town, ...people].flat()), gl.DYNAMIC_DRAW);
    towers.count = town.length + people.length;
    const r = dice(5), at = [];
    for (let x = -220; x < 220; x += 3.1) at.push([x, .75, 1.6, 0, 0, 5, 0, 0]);
    for (let i = 0; i < 74; i++) { const way = i % 2 ? 1 : -1; at.push([r() * 260 - 130, .32, way > 0 ? .9 : .1, way * (3 + r() * 3.4), 1, 4.4, 0, 0]); }
    for (const f of folk) if (f.style !== 1) at.push([f.x, f.high * (f.style ? 1.08 : 1.13) + .1, f.z, 0, 2, 9, f.seed, 0]);
    gl.bindBuffer(gl.ARRAY_BUFFER, dots.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(at.flat()), gl.DYNAMIC_DRAW);
    dots.count = at.length;
  }

  function start() {
    box = document.getElementById("sky"); canvas = box.querySelector("canvas");
    gl = canvas.getContext("webgl2", { alpha: false, antialias: false, powerPreference: "low-power" });
    if (!gl) return document.body.classList.add("no-city");
    try { programs = { tower: build(TOWER_VS, TOWER_FS), dot: build(DOT_VS, DOT_FS), full: build(FULL_VS, FULL_FS) }; }
    catch (error) { console.error(error); gl = null; return document.body.classList.add("no-city"); }
    // A box with no floor: nobody sees it.
    const face = (n, a, b, c, d) => [a, b, c, a, c, d].flatMap(p => [...p, ...n]), y = [0, 1], h = .5;
    const cube = [
      face([0, 0, 1], [-h, 0, h], [h, 0, h], [h, 1, h], [-h, 1, h]), face([1, 0, 0], [h, 0, h], [h, 0, -h], [h, 1, -h], [h, 1, h]),
      face([-1, 0, 0], [-h, 0, -h], [-h, 0, h], [-h, 1, h], [-h, 1, -h]), face([0, 1, 0], [-h, 1, h], [h, 1, h], [h, 1, -h], [-h, 1, -h]),
    ].flat();
    const lay = (sizes, stride, each) => { let from = 0; for (const [slot, n] of sizes) { gl.enableVertexAttribArray(slot); gl.vertexAttribPointer(slot, n, gl.FLOAT, false, stride * 4, from * 4); if (each) gl.vertexAttribDivisor(slot, 1); from += n; } };
    towers = { vao: gl.createVertexArray(), buffer: gl.createBuffer(), count: 0 };
    gl.bindVertexArray(towers.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(cube), gl.STATIC_DRAW); lay([[0, 3], [1, 3]], 6);
    gl.bindBuffer(gl.ARRAY_BUFFER, towers.buffer); lay([[2, 3], [3, 3], [4, 4]], 10, true);
    dots = { vao: gl.createVertexArray(), buffer: gl.createBuffer(), count: 0 };
    gl.bindVertexArray(dots.vao); gl.bindBuffer(gl.ARRAY_BUFFER, dots.buffer); lay([[0, 4], [1, 4]], 8);
    town = layTown();
    raise();
    Object.assign(cam, SHOTS[shot], { back: SHOTS[shot].back + (still ? 0 : 34), up: SHOTS[shot].up + (still ? 0 : 7) });
    canvas.addEventListener("webglcontextlost", () => { gl = null; document.body.classList.add("no-city"); });
    addEventListener("resize", () => still && once());
    addEventListener("scroll", sink, { passive: true });
    document.addEventListener("visibilitychange", wake);
    document.addEventListener("pointermove", point, { passive: true });
    document.addEventListener("click", e => { if (over && open(e)) document.dispatchEvent(new CustomEvent("tower", { detail: over.id })); });
    began = last = performance.now();
    wake();
  }

  function size() {
    // Sharp enough to be crisp, small enough that a 4K screen stays smooth,
    // and less sharp again on a machine that still cannot keep up.
    high = box.clientHeight;
    const w = box.clientWidth, ratio = Math.min(devicePixelRatio || 1, 2, Math.sqrt(2.2e6 / (w * high))) * quality, W = Math.round(w * ratio), H = Math.round(high * ratio);
    if (target?.w === W && target.h === H) return;
    if (target) { gl.deleteTexture(target.texture); gl.deleteRenderbuffer(target.colour); gl.deleteRenderbuffer(target.depth); gl.deleteFramebuffer(target.draw); gl.deleteFramebuffer(target.read); }
    canvas.width = W; canvas.height = H;
    const samples = Math.min(4, gl.getParameter(gl.MAX_SAMPLES)), t = target = { w: W, h: H, ratio };
    t.colour = gl.createRenderbuffer(); gl.bindRenderbuffer(gl.RENDERBUFFER, t.colour); gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, gl.RGBA8, W, H);
    t.depth = gl.createRenderbuffer(); gl.bindRenderbuffer(gl.RENDERBUFFER, t.depth); gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, gl.DEPTH_COMPONENT24, W, H);
    t.draw = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, t.draw);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, t.colour); gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, t.depth);
    t.texture = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t.texture); gl.texStorage2D(gl.TEXTURE_2D, 7, gl.RGBA8, W, H);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    t.read = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, t.read); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t.texture, 0);
  }

  // Where the camera is, and so where anything in the city lands on screen.
  let see = null;
  function look(time) {
    const w = box.clientWidth, aspect = w / high, narrow = w < 720;
    // On a phone your tower stands in the middle, and otherwise off to the right of the words.
    const side = narrow ? 0 : cam.side, drift = still ? 0 : Math.sin(time * .07) * 2.6 + mouse.x * 2.2;
    const eye = [cam.x + drift, cam.up, cam.back * (narrow ? 1.38 : 1)], shiftX = side * 2, shiftY = 1 - 2 * cam.shore + LENS * eye[1] / eye[2];
    see = { w, eye, lens: [LENS / aspect, LENS], shift: [shiftX, shiftY], shore: 1 - cam.shore, glow: shiftX * aspect };
  }
  function project(x, y, z) {
    const d = see.eye[2] - z;
    return [(see.lens[0] * (x - see.eye[0]) / d + see.shift[0] + 1) / 2 * see.w, (1 - (see.lens[1] * (y - see.eye[1]) / d + see.shift[1])) / 2 * high];
  }

  function draw(now) {
    const dt = Math.min(.05, (now - last) / 1000), age = (now - began) / 1000, time = still ? 40 : 40 + age, to = { ...SHOTS[shot], x: (folk.find(f => f.id === who) ?? folk.find(f => f.mine))?.x ?? 0 }, ease = still ? 1 : 1 - Math.exp(-dt * 2.4);
    last = now;
    busy = age < 5 || wave && now - wave.at < 7000 || Math.abs(mouse.px - mouse.x) > .02;
    for (const k in cam) { if (Math.abs(to[k] - cam[k]) > .002 * Math.abs(to[k] || 1)) busy = true; cam[k] += (to[k] - cam[k]) * ease; }
    mouse.x += (mouse.px - mouse.x) * (still ? 1 : 1 - Math.exp(-dt * 2));
    let moved = false;
    for (const f of folk) if (Math.abs(f.want - f.high) > .01) { f.high += (f.want - f.high) * (still ? 1 : 1 - Math.exp(-dt * 1.8)); moved = true; }
    if (moved) raise();
    size(); look(time);
    const { w: W, h: H, ratio } = target, grow = still ? 2 : age / 2.6, lights = still ? 1 : Math.min(1, Math.max(0, (age - 1) / 2.4));
    const use = p => {
      gl.useProgram(p.program);
      const a = p.at, u = (name, how, ...v) => a[name] && gl[how](a[name], ...v);
      u("uSize", "uniform2f", W, H); u("uTime", "uniform1f", time); u("uHorizon", "uniform1f", see.shift[1]); u("uGlowX", "uniform1f", see.glow);
      u("uEye", "uniform3f", ...see.eye); u("uLens", "uniform2f", ...see.lens); u("uShift", "uniform2f", ...see.shift);
      u("uGrow", "uniform1f", grow); u("uLights", "uniform1f", lights); u("uShore", "uniform1f", see.shore); u("uRatio", "uniform1f", ratio);
      const old = wave && (now - wave.at) / 1000;
      u("uWave", "uniform4f", wave?.x ?? 0, wave?.z ?? 0, wave && old < 7 && !still ? old : -1, wave?.reach ?? 1);
    };
    gl.bindFramebuffer(gl.FRAMEBUFFER, target.draw); gl.viewport(0, 0, W, H);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST); gl.disable(gl.BLEND); gl.enable(gl.CULL_FACE);
    use(programs.tower); gl.bindVertexArray(towers.vao); gl.drawArraysInstanced(gl.TRIANGLES, 0, 24, towers.count);
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE); gl.depthMask(false);
    use(programs.dot); gl.bindVertexArray(dots.vao); gl.drawArrays(gl.POINTS, 0, dots.count);
    gl.depthMask(true); gl.disable(gl.BLEND); gl.disable(gl.DEPTH_TEST);
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, target.draw); gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, target.read);
    gl.blitFramebuffer(0, 0, W, H, 0, 0, W, H, gl.COLOR_BUFFER_BIT, gl.NEAREST);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.bindTexture(gl.TEXTURE_2D, target.texture); gl.generateMipmap(gl.TEXTURE_2D);
    use(programs.full); gl.drawArrays(gl.TRIANGLES, 0, 3);
    label(tags.mine, folk.find(f => f.mine), grow > 1 && shot === "home" && over?.id !== mineId);
    // The tower under the pointer, or the one whose profile is open.
    const named = over ?? folk.find(f => f.id === who);
    label(tags.over, named, named && grow > 1);
  }
  function label(node, f, on) {
    if (!node) return;
    node.classList.toggle("on", Boolean(f && on));
    if (!f || !on) return;
    const [name, sum] = node.children, called = f.mine ? "You" : f.name, worth = node === tags.over ? CITY.money(f.amount) : "";
    if (name.textContent !== called) name.textContent = called;
    if (sum.textContent !== worth) sum.textContent = worth;
    const [x, y] = project(f.x, f.high * [1.13, 1, 1.08][f.style], f.z);
    node.style.transform = `translate(${Math.min(see.w - 74, Math.max(74, x)).toFixed(1)}px, ${(y - 12 + (still ? 0 : scrollY * .3)).toFixed(1)}px) translate(-50%, -100%)`;
  }

  // Runs only while someone can see it.
  const seen = () => !document.hidden && box.getBoundingClientRect().bottom > 0;
  function wake() { if (gl && !running && seen()) { running = true; last = performance.now(); requestAnimationFrame(loop); } }
  function loop(now) {
    if (!gl || !seen()) { running = false; return; }
    // Half the frames are plenty while nothing but the water and lights move.
    if (!still && !busy && now - last < 30) return requestAnimationFrame(loop);
    slow = busy && now - last > 40 ? slow + 1 : Math.max(0, slow - 1);
    if (slow > 25 && quality > .5) { quality *= .75; slow = 0; }
    draw(now);
    if (still) { running = false; return; }
    requestAnimationFrame(loop);
  }
  const sink = () => { if (!still) canvas.style.transform = `translateY(${(scrollY * .3).toFixed(1)}px)`; wake(); };
  const once = () => { if (still) wake(); };

  // The page's own words and buttons come first; the city gets what is left.
  const open = e => !e.target.closest("a, button, input, select, dialog, .bar, .shell");
  function point(e) {
    mouse.px = e.clientX / innerWidth * 2 - 1;
    const before = over;
    over = null;
    if (see && shot === "home" && e.pointerType !== "touch" && open(e)) {
      const y = e.clientY - (still ? 0 : scrollY * .3) - box.getBoundingClientRect().top;
      for (const f of folk) {
        const d = f.z + f.d / 2, [left, top] = project(f.x - f.w / 2, f.high, d), [right, foot] = project(f.x + f.w / 2, 0, d);
        if (e.clientX >= left && e.clientX <= right && y >= top - 6 && y <= foot) over = f;
      }
    }
    if (over === before) return;
    document.documentElement.style.cursor = over ? "pointer" : "";
    once();
  }

  return {
    money: String,
    start() {
      for (const key of ["mine", "over"]) { const t = tags[key] = document.createElement("div"); t.className = "tag"; t.append(document.createElement("b"), document.createElement("span")); document.getElementById("sky").append(t); }
      start();
    },
    people(rows, me) {
      const key = JSON.stringify([me, rows.map(r => [r.id, r.name, r.amount])]);
      if (this._key === key) return;
      this._key = key;
      settle(rows, me); once();
    },
    // Which of the shots above, and whose tower to stand in front of.
    scene(name, id = null) { shot = name; who = id; over = null; document.documentElement.style.cursor = ""; wake(); },
    // Light spreads from a tower: across the city for a win, and no further
    // than the tower itself for everything else.
    shine(id, far = false) {
      const f = folk.find(p => p.id === id);
      if (f && (!wave || performance.now() - wave.at > (wave.reach > 99 ? 7000 : far ? 0 : 1500))) wave = { x: f.x, z: f.z, at: performance.now(), reach: far ? 170 : 13 };
    },
  };
})();
