// The city on the Economy page. A night city: every member is a building, as
// tall as their net worth on a log scale. The lit block at street level is cash
// and the yellow tower on top of it is Flyxcoin at today's price. The richest
// stand in the middle and the members' district grows outward by rank, so its
// shape is the economy's; a dot on each roof names its owner on hover. Around
// it is a city of ordinary buildings, so the district reads as part of a place
// rather than a chart. A beam rises when a balance changes.
//
// Loaded with three.js the first time the page is opened. Uses app.js.
"use strict";

window.startSkyline = overview => {
const INK = { night: "#0d0e10", road: "#5a5d66", cash: "#3fb4ff", coins: "#ffc83d", up: "#33cf86", down: "#ff4d5e", star: "#c4c7ce" };
const LOT = 1.3, ROAD = 1.1, STOREY = 0.22, TOWER = 10, FLARE_MS = 2400, BLOCKS = 9, CITY = 46;
const buildings = new Map(); // id -> building, see addBuilding
const orbit = { angle: 0.7, tilt: 0.22, dist: 30, look: 3, drag: null };

// Blocks of three lots by three, with a road between blocks. The middle
// block is centred on the origin, so the city is symmetric about it.
const lotAt = g => g * LOT + Math.floor((g + 1) / 3) * ROAD;
const ROADS = [];
for (let b = -BLOCKS; b < BLOCKS; b++) ROADS.push((lotAt(3 * b + 1) + lotAt(3 * b + 2)) / 2);
// Lots nearest the middle first, so the member ranked n always gets lot n.
const LOTS = [];
const EDGE = 3 * BLOCKS + 1;
for (let gx = -EDGE; gx <= EDGE; gx++) for (let gz = -EDGE; gz <= EDGE; gz++) {
  const lot = [lotAt(gx), lotAt(gz)];
  if (Math.hypot(...lot) <= CITY) LOTS.push(lot);
}
LOTS.sort((a, b) => Math.hypot(...a) - Math.hypot(...b) || Math.atan2(a[1], a[0]) - Math.atan2(b[1], b[0]));

// A small, stable random number per key, so the city keeps its shape.
const noise = key => { const x = Math.sin(key * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x); };

const sky = (() => {
  try {
    const renderer = new THREE.WebGLRenderer({ canvas: $("skyline"), antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
    const scene = new THREE.Scene(), night = new THREE.Color(INK.night);
    renderer.setClearColor(night);
    // Night overhead, lifting to a grey haze at the horizon.
    // The haze is also the fog's colour, so the far city dissolves into the
    // glow rather than stopping at an edge.
    const haze = new THREE.Color(0x35373c), high = new THREE.Color(0x1e1f22), tone = new THREE.Color();
    const dome = new THREE.SphereGeometry(300, 32, 16), tones = [];
    for (let i = 0; i < dome.attributes.position.count; i++) {
      const up = Math.max(0, dome.attributes.position.getY(i) / 300);
      tone.copy(haze).lerp(high, Math.min(1, up / 0.18));
      if (up > 0.18) tone.lerp(night, Math.min(1, (up - 0.18) / 0.5));
      tones.push(tone.r, tone.g, tone.b);
    }
    dome.setAttribute("color", new THREE.Float32BufferAttribute(tones, 3));
    const heavens = new THREE.Mesh(dome, new THREE.MeshBasicMaterial({ vertexColors: true, side: THREE.BackSide, fog: false, depthWrite: false }));
    heavens.renderOrder = -1;
    scene.fog = new THREE.Fog(haze, 40, 110);
    // Searchlights sweeping the sky from the far side of town.
    const cone = new THREE.ConeGeometry(2.2, 70, 24, 1, true).rotateX(Math.PI).translate(0, 35, 0);
    const searchlights = [0.5, 2.6, 4.4].map((a, i) => {
      const light = new THREE.Mesh(cone, new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.045, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide, fog: false }));
      light.position.set(Math.cos(a) * 40, 0, Math.sin(a) * 40);
      light.userData.phase = i * 2.1;
      return light;
    });
    scene.add(new THREE.HemisphereLight(INK.cash, night, 0.25));
    const moon = new THREE.DirectionalLight(0xdfe6f0, 0.35);
    moon.position.set(-30, 40, 20);

    const ground = new THREE.Mesh(new THREE.PlaneGeometry(600, 600), new THREE.MeshLambertMaterial({ color: 0x0b0c0e }));
    ground.rotation.x = -Math.PI / 2;
    // Each block sits on a pavement a shade lighter than the road around it.
    const side = 3 * LOT, pads = new THREE.InstancedMesh(new THREE.PlaneGeometry(side, side).rotateX(-Math.PI / 2), new THREE.MeshLambertMaterial({ color: 0x1a1c1f }), (2 * BLOCKS + 1) ** 2);
    const place = new THREE.Matrix4();
    let n = 0;
    for (let bx = -BLOCKS; bx <= BLOCKS; bx++) for (let bz = -BLOCKS; bz <= BLOCKS; bz++) pads.setMatrixAt(n++, place.makeTranslation(lotAt(3 * bx), 0.005, lotAt(3 * bz)));
    // Road markings, and street lamps down both sides of every road.
    const lines = [], lamps = [], end = lotAt(EDGE) + LOT;
    for (const r of ROADS) {
      lines.push(r, 0.01, -end, r, 0.01, end, -end, 0.01, r, end, 0.01, r);
      for (let t = -end; t <= end; t += LOT) for (const s of [-0.45, 0.45]) lamps.push(r + s * ROAD, 0.12, t, t, 0.12, r + s * ROAD);
    }
    const roadGeo = new THREE.BufferGeometry(), lampGeo = new THREE.BufferGeometry();
    roadGeo.setAttribute("position", new THREE.Float32BufferAttribute(lines, 3));
    lampGeo.setAttribute("position", new THREE.Float32BufferAttribute(lamps, 3));
    const roads = new THREE.LineSegments(roadGeo, new THREE.LineBasicMaterial({ color: INK.road, transparent: true, opacity: 0.35 }));
    const streetLamps = new THREE.Points(lampGeo, new THREE.PointsMaterial({ color: 0xffc83d, size: 2, sizeAttenuation: false, transparent: true, opacity: 0.8 }));

    const stars = new THREE.BufferGeometry(), at = [];
    for (let i = 0; i < 500; i++) {
      const a = Math.random() * Math.PI * 2, e = 0.1 + Math.random() * 1.3;
      at.push(Math.cos(a) * Math.cos(e) * 200, Math.sin(e) * 200, Math.sin(a) * Math.cos(e) * 200);
    }
    stars.setAttribute("position", new THREE.Float32BufferAttribute(at, 3));
    const starMat = new THREE.PointsMaterial({ color: INK.star, size: 1.3, sizeAttenuation: false, fog: false, transparent: true, opacity: 0.55 });

    // The median is a faint yellow plane across the district: everyone whose
    // roof clears it is better off than half the server.
    const median = new THREE.Mesh(new THREE.CircleGeometry(1, 64), new THREE.MeshBasicMaterial({ color: INK.coins, transparent: true, opacity: 0.07, side: THREE.DoubleSide, depthWrite: false }));
    median.rotation.x = -Math.PI / 2;
    const rim = [];
    for (let i = 0; i < 64; i++) rim.push(new THREE.Vector3(Math.cos(i / 64 * Math.PI * 2), Math.sin(i / 64 * Math.PI * 2), 0));
    median.add(new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(rim), new THREE.LineBasicMaterial({ color: INK.coins, transparent: true, opacity: 0.5 })));

    // One tile of windows, eight across and sixteen storeys, some dark. Its
    // corner pixel is dark, which is what a roof samples.
    const tile = document.createElement("canvas");
    tile.width = 64; tile.height = 128;
    const g = tile.getContext("2d");
    g.fillStyle = "#000"; g.fillRect(0, 0, 64, 128);
    for (let y = 0; y < 16; y++) for (let x = 0; x < 8; x++) {
      if (Math.random() < 0.42) continue;
      const v = 110 + Math.floor(Math.random() * 146);
      g.fillStyle = `rgb(${v},${v},${v})`;
      g.fillRect(x * 8 + 2, y * 8 + 2, 4, 5);
    }
    const windows = new THREE.CanvasTexture(tile);
    windows.wrapS = windows.wrapT = THREE.RepeatWrapping;
    windows.magFilter = THREE.NearestFilter;
    windows.anisotropy = renderer.capabilities.getMaxAnisotropy();

    // A soft round dot for the members' roofs.
    const disc = document.createElement("canvas");
    disc.width = disc.height = 32;
    const d = disc.getContext("2d"), glow = d.createRadialGradient(16, 16, 0, 16, 16, 16);
    glow.addColorStop(0, "#fff"); glow.addColorStop(0.45, "#fff"); glow.addColorStop(0.6, "rgba(255,255,255,.35)"); glow.addColorStop(1, "rgba(255,255,255,0)");
    d.fillStyle = glow; d.fillRect(0, 0, 32, 32);
    const dots = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({ size: 9, sizeAttenuation: false, map: new THREE.CanvasTexture(disc), vertexColors: true, transparent: true, depthWrite: false }));

    for (const name of ["position", "color"]) dots.geometry.setAttribute(name, new THREE.Float32BufferAttribute([], 3));
    scene.add(heavens, ...searchlights, moon, ground, pads, roads, streetLamps, new THREE.Points(stars, starMat), median, dots);
    return {
      renderer, scene, median, windows, dots, searchlights, w: 0, h: 0, radius: 0, medianY: 0, tallest: 1, order: [], filler: null, fillFrom: -1, hover: null,
      camera: new THREE.PerspectiveCamera(36, 1, 0.1, 500),
      box: new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0),
      beam: new THREE.CylinderGeometry(1, 1, 1, 16, 1, true).translate(0, 0.5, 0),
      roof: new THREE.MeshLambertMaterial({ color: 0x17181a }),
      town: new THREE.MeshLambertMaterial({ color: 0x222428, emissive: 0xffe3b8, emissiveMap: windows, emissiveIntensity: 0.6 }),
    };
  } catch (error) {
    // No WebGL (or no three.js): say so rather than leave a blank panel.
    console.error("The skyline could not start", error);
    $("skyline").replaceWith(Object.assign(document.createElement("p"), { textContent: "The skyline needs WebGL, which this browser has switched off." }));
    return null;
  }
})();

// BoxGeometry's faces run +x, -x, +y, -y, +z, -z: the four walls get windows,
// the roof and floor (+y, -y) do not.
const walls = facade => [facade, facade, sky.roof, sky.roof, facade, facade];

// Every lot the members do not take gets an ordinary building, lower toward
// the edge of town and dimly lit, all merged into one mesh so a city of a
// thousand buildings is one draw call. Each box's UVs are scaled to its own
// size, so its windows are the same size as the members'.
function buildTown(from) {
  if (sky.filler) { sky.scene.remove(sky.filler); sky.filler.geometry.dispose(); }
  const pos = [], nor = [], uv = [], index = [];
  LOTS.slice(from).forEach(([x, z], i) => {
    const key = from + i, edge = Math.hypot(x, z) / CITY;
    const w = LOT * (0.6 + 0.3 * noise(key)), dpt = LOT * (0.6 + 0.3 * noise(key + 0.5));
    // A few blocks out of town are downtowns of their own, so the horizon has a skyline.
    const pitch = 3 * LOT + ROAD, block = Math.round(x / pitch) * 73 + Math.round(z / pitch);
    const downtown = edge > 0.6 && noise(block + 0.33) > 0.85 ? 2.5 + 2 * noise(key + 0.6) : 1;
    const h = (0.4 + noise(key + 0.25) ** 2 * TOWER * 0.35 * (1 - 0.75 * edge)) * downtown;
    const box = new THREE.BoxGeometry(w, h, dpt).translate(x, h / 2, z);
    const u = box.attributes.uv, du = noise(key + 0.75) * 8, dv = noise(key + 0.9) * 16;
    for (let v = 0; v < u.count; v++) {
      const face = Math.floor(v / 4), across = face < 2 ? dpt : w;
      if (face === 2 || face === 3) u.setXY(v, 0, 0);
      else u.setXY(v, du + u.getX(v) * across / (8 * STOREY), dv + u.getY(v) * h / (16 * STOREY));
    }
    const offset = pos.length / 3;
    pos.push(...box.attributes.position.array);
    nor.push(...box.attributes.normal.array);
    uv.push(...u.array);
    index.push(...Array.from(box.index.array, k => k + offset));
    box.dispose();
  });
  const town = new THREE.BufferGeometry();
  town.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  town.setAttribute("normal", new THREE.Float32BufferAttribute(nor, 3));
  town.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
  town.setIndex(index);
  sky.filler = new THREE.Mesh(town, sky.town);
  sky.scene.add(sky.filler);
  sky.fillFrom = from;
}

function addBuilding(id) {
  const facade = colour => {
    const map = sky.windows.clone();
    map.needsUpdate = true;
    map.offset.set(Math.random(), Math.random());
    return new THREE.MeshLambertMaterial({ color: 0x17181a, emissive: colour, emissiveMap: map });
  };
  const cashMat = facade(INK.cash), coinMat = facade(INK.coins);
  const base = new THREE.Mesh(sky.box, walls(cashMat));
  const top = new THREE.Mesh(sky.box, walls(coinMat));
  const beam = new THREE.Mesh(sky.beam, new THREE.MeshBasicMaterial({ transparent: true, blending: THREE.AdditiveBlending, depthWrite: false }));
  const group = new THREE.Group();
  group.add(base, top, beam);
  base.userData.id = top.userData.id = id;
  sky.scene.add(group);
  // A footprint of its own, so the district is not a grid of identical blocks.
  const n = [...String(id)].reduce((s, c) => (s * 31 + c.charCodeAt(0)) % 997, 7);
  const b = { id, group, base, top, beam, cashMat, coinMat, width: LOT * (0.66 + (n % 20) / 80), h: 0, x: null, z: null, flare: null };
  buildings.set(id, b);
  return b;
}

function removeBuilding(id, b) {
  sky.scene.remove(b.group);
  for (const mat of [b.cashMat, b.coinMat]) { mat.emissiveMap.dispose(); mat.dispose(); }
  b.beam.material.dispose();
  buildings.delete(id);
}

const seen = new Map(); // id -> { cash, coins }, as of the last poll
let lastFees = null;
function skylineUpdate(overview) {
  if (!sky) return;
  const price = overview.market.price;
  // The creator's fees are not the creator playing, so they raise no beam.
  // The count restarts with the bot, which reads as no fees that poll.
  const [creatorId, fees] = overview.creator_fees ?? [null, 0];
  const feeDelta = lastFees !== null && fees >= lastFees ? fees - lastFees : 0;
  lastFees = fees;
  const changes = [];
  for (const [id, , cash, coins] of overview.members) {
    const before = seen.get(id);
    seen.set(id, { cash, coins });
    if (!before) continue;
    const dCash = cash - before.cash - (id === creatorId ? feeDelta : 0), dCoins = coins - before.coins;
    if (dCash || dCoins) changes.push({ id, dCash, dCoins });
  }
  const present = new Set();
  overview.members.forEach(([id, name, cash, coins], rank) => {
    const b = buildings.get(id) ?? addBuilding(id);
    Object.assign(b, { name, cash, coins, rank, worth: Math.max(0, cash + coins * price) });
    present.add(id);
  });
  for (const [id, b] of buildings) if (!present.has(id)) removeBuilding(id, b);
  for (const c of changes) {
    const b = buildings.get(c.id);
    if (b) b.flare = { start: performance.now(), up: c.dCash + c.dCoins * price >= 0 };
  }

  // Heights are logarithmic over whole decades: balances span orders of
  // magnitude, and a linear scale would flatten everyone but the richest.
  const worths = [...buildings.values()].map(b => b.worth), positive = worths.filter(v => v > 0);
  let lo = positive.length ? Math.floor(Math.log10(Math.min(...positive))) : 3;
  const hi = positive.length ? Math.max(lo + 1, Math.ceil(Math.log10(Math.max(...positive)))) : 6;
  if (hi - lo < 2) lo = hi - 2;
  const height = v => 0.3 + ((Math.log10(Math.max(v, 10 ** lo)) - lo) / (hi - lo)) * TOWER;
  sky.tallest = 1;
  for (const b of buildings.values()) {
    b.th = height(b.worth);
    sky.tallest = Math.max(sky.tallest, b.th);
    b.share = b.worth > 0 ? Math.min(1, (b.coins * price) / b.worth) : 0;
    [b.tx, b.tz] = LOTS[Math.min(b.rank, LOTS.length - 1)];
    if (b.x === null) { b.x = b.tx; b.z = b.tz; }
  }
  const taken = Math.min(buildings.size, LOTS.length);
  if (taken !== sky.fillFrom) buildTown(taken);
  sky.radius = taken ? Math.hypot(...LOTS[taken - 1]) + LOT : LOT;
  sky.order = [...buildings.values()];
  sky.dots.geometry.setAttribute("position", new THREE.BufferAttribute(new Float32Array(sky.order.length * 3), 3));
  sky.dots.geometry.setAttribute("color", new THREE.BufferAttribute(new Float32Array(sky.order.length * 3), 3));

  worths.sort((a, b) => a - b);
  const median = worths.length % 2 ? worths[(worths.length - 1) / 2] : (worths[worths.length / 2 - 1] + worths[worths.length / 2]) / 2;
  sky.medianY = worths.length ? height(median) : 0;
  sky.median.visible = worths.length > 0;
  $("skyline-median").textContent = worths.length ? `Median ${short(median)}` : "";
  if (REDUCED) drawSkyline(performance.now());
}

// Windows stay one size however tall a building grows.
const fitWindows = (mat, w, h) => mat.emissiveMap.repeat.set(w / (8 * STOREY), h / (16 * STOREY));

function drawSkyline(now) {
  if (!sky) return;
  const canvas = sky.renderer.domElement, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  if (w !== sky.w || h !== sky.h) {
    sky.renderer.setSize(w, h, false);
    sky.camera.aspect = w / h;
    sky.camera.updateProjectionMatrix();
    sky.w = w; sky.h = h;
  }
  const k = REDUCED ? 1 : 0.07;

  // Stand back just far enough that the whole district, tallest tower
  // included, fits the frame at any angle: a sphere around it, fitted to
  // whichever field of view is narrower. A wide panel shows town either side.
  if (!REDUCED && !orbit.drag) orbit.angle += 0.0004;
  const half = THREE.MathUtils.degToRad(sky.camera.fov / 2), across = Math.atan(Math.tan(half) * sky.camera.aspect);
  const reach = Math.hypot(sky.radius, sky.tallest / 2) / Math.sin(Math.min(half, across));
  orbit.dist += (Math.max(8, reach) - orbit.dist) * k;
  orbit.look += (sky.tallest / 2 - orbit.look) * k;
  const { angle, tilt, dist, look } = orbit;
  sky.camera.position.set(Math.cos(angle) * Math.cos(tilt) * dist, look + Math.sin(tilt) * dist, Math.sin(angle) * Math.cos(tilt) * dist);
  sky.camera.lookAt(0, look, 0);
  // The district is sharp and the town beyond it fades into the haze.
  sky.scene.fog.near = dist * 0.8;
  sky.scene.fog.far = dist * 3.2;
  for (const light of sky.searchlights) {
    const t = REDUCED ? 0 : now / 1000 + light.userData.phase;
    light.rotation.set(0.3 * Math.cos(t / 5.3), 0, 0.35 * Math.sin(t / 4));
  }

  sky.median.position.y += (sky.medianY - sky.median.position.y) * k;
  sky.median.scale.setScalar(sky.radius);

  const spots = sky.dots.geometry.attributes.position, tints = sky.dots.geometry.attributes.color, tint = new THREE.Color();
  sky.order.forEach((b, i) => {
    b.h += (b.th - b.h) * k;
    b.x += (b.tx - b.x) * k;
    b.z += (b.tz - b.z) * k;
    const w = b.width, tw = w * 0.7, topH = b.h * b.share, baseH = Math.max(0.05, b.h - topH);
    b.group.position.set(b.x, 0, b.z);
    b.base.scale.set(w, baseH, w);
    b.top.visible = topH > 0.02;
    b.top.scale.set(tw, Math.max(0.001, topH), tw);
    b.top.position.y = baseH;
    fitWindows(b.cashMat, w, baseH);
    fitWindows(b.coinMat, tw, topH);
    b.roofY = baseH + (b.top.visible ? topH : 0);

    // A changed balance: the windows flare and a beam rises off the roof.
    const age = b.flare ? now - b.flare.start : Infinity;
    if (age >= FLARE_MS) b.flare = null;
    const lit = age < FLARE_MS, t = REDUCED ? 0.5 : Math.min(1, age / FLARE_MS);
    b.cashMat.emissiveIntensity = b.coinMat.emissiveIntensity = lit ? 1 + 1.6 * (1 - t) : 1;
    b.beam.visible = lit;
    if (lit) {
      b.beam.material.color.set(b.flare.up ? INK.up : INK.down);
      b.beam.material.opacity = 0.5 * (1 - t);
      b.beam.position.y = b.roofY;
      b.beam.scale.set(tw * 0.3, 2 + 10 * Math.sqrt(t), tw * 0.3);
    }

    // The roof's dot: yellow under the pointer, the beam's colour while flaring.
    spots.setXYZ(i, b.x, b.roofY + 0.2, b.z);
    tint.set(sky.hover === b ? INK.coins : lit ? (b.flare.up ? INK.up : INK.down) : INK.cash);
    tints.setXYZ(i, tint.r, tint.g, tint.b);
  });
  spots.needsUpdate = tints.needsUpdate = true;
  sky.renderer.render(sky.scene, sky.camera);
}

if (sky) {
  const canvas = sky.renderer.domElement, tip = $("skyline-tip");
  const line = text => Object.assign(document.createElement("span"), { textContent: text });
  const point = (b, box) => {
    const p = new THREE.Vector3(b.x, b.roofY + 0.2, b.z).project(sky.camera);
    return [((p.x + 1) / 2) * box.width, ((1 - p.y) / 2) * box.height];
  };
  const hover = b => {
    sky.hover = b;
    if (REDUCED) drawSkyline(performance.now());
  };
  canvas.addEventListener("pointerdown", e => {
    orbit.drag = { x: e.clientX, y: e.clientY };
    canvas.setPointerCapture(e.pointerId);
    tip.hidden = true;
    hover(null);
  });
  canvas.addEventListener("pointerup", () => { orbit.drag = null; });
  canvas.addEventListener("pointermove", e => {
    if (orbit.drag) {
      orbit.angle += (e.clientX - orbit.drag.x) * 0.006;
      orbit.tilt = Math.min(1.2, Math.max(0.05, orbit.tilt + (e.clientY - orbit.drag.y) * 0.004));
      orbit.drag = { x: e.clientX, y: e.clientY };
      if (REDUCED) drawSkyline(performance.now());
      return;
    }
    // The nearest roof dot within reach of the pointer.
    const box = canvas.getBoundingClientRect(), mx = e.clientX - box.left, my = e.clientY - box.top;
    let best = null, bestDistance = 12, at = null;
    for (const b of buildings.values()) {
      if (b.roofY === undefined) continue;
      const [x, y] = point(b, box), d = Math.hypot(x - mx, y - my);
      if (d < bestDistance) { best = b; bestDistance = d; at = [x, y]; }
    }
    tip.hidden = !best;
    if (best !== sky.hover) hover(best);
    if (!best) return;
    tip.style.left = at[0] + "px";
    tip.style.top = at[1] + "px";
    tip.replaceChildren(Object.assign(document.createElement("b"), { textContent: best.name }), line(`#${best.rank + 1}, worth ${money(best.worth)}`), line(`${money(best.cash)} cash, ${whole(best.coins)} FLX`));
  });
  canvas.addEventListener("pointerleave", () => { tip.hidden = true; hover(null); });
}

// Drawn only while it can be seen, and not at all on another page.
let running = true, seenNow = true;
const watcher = new IntersectionObserver(entries => { seenNow = entries.at(-1).isIntersecting; });
if (sky) watcher.observe(sky.renderer.domElement);
const frame = now => {
  if (!running) return;
  if (seenNow) drawSkyline(now);
  requestAnimationFrame(frame);
};
window.skylineUpdate = skylineUpdate;
window.stopSkyline = () => {
  running = false;
  watcher.disconnect();
  sky?.renderer.dispose();
  sky?.renderer.forceContextLoss();
  window.skylineUpdate = window.stopSkyline = undefined;
};
skylineUpdate(overview);
if (sky && !REDUCED) requestAnimationFrame(frame);
};
