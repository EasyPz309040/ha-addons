// Reads enough G-code to draw its tool path: straight moves, arcs and drilling
// cycles. It is not an interpreter; what it cannot follow is listed in warnings.
// The whole path is kept, however long the file: beyond this many points, detail
// finer than a growing step is left out of the drawing.
const DRAWN_MAX = 200000;

// Drops the points nearer than step to the one kept before, but never a line's end.
function thin(path, step) {
  let kept = 0, last = null;
  for (let i = 0; i < path.length; i++) {
    const p = path[i];
    if (!p || !last || i + 1 === path.length || !path[i + 1] ||
        Math.hypot(p[0] - last[0], p[1] - last[1], p[2] - last[2]) >= step) {
      path[kept++] = p;
      last = p;
    }
  }
  path.length = kept;
}

function newBox() { return [0, 1, 2].map(() => [Infinity, -Infinity]); }
function grow(box, p) {
  for (let i = 0; i < 3; i++) {
    if (p[i] < box[i][0]) box[i][0] = p[i];
    if (p[i] > box[i][1]) box[i][1] = p[i];
  }
}

function parseGcode(text) {
  const rapid = [], feed = [], warnings = new Set();
  const pos = [null, null, null];
  let motion = null, absolute = true, arcAbsolute = false, plane = 17, unit = 1;
  let toInitial = true, cycleR = null, cycleZ = null;

  // Sizes are measured on every point, also those the drawing leaves out.
  const cuts = newBox(), all = newBox();
  let step = 0.05;
  // ends holds, for each path, where it stands now: its last point may be left out.
  const ends = new Map();
  const close = path => {
    const end = ends.get(path);
    if (end && path[path.length - 1] !== end) path.push(end);
  };
  const add = (path, from, to) => {
    if (ends.get(path) !== from) {
      close(path);
      path.push(null, from);
    }
    const last = path[path.length - 1];
    if (Math.hypot(to[0] - last[0], to[1] - last[1], to[2] - last[2]) >= step) path.push(to);
    ends.set(path, to);
    for (const p of [from, to]) {
      grow(all, p);
      if (path === feed) grow(cuts, p);
    }
    while (rapid.length + feed.length > DRAWN_MAX && step < 1000) {
      step *= 2;
      thin(rapid, step);
      thin(feed, step);
      warnings.add("A long file: fine detail is left out of the drawing.");
    }
  };
  // Draws to a point, once it is known where the move starts in X and Y.
  let last = null;
  const go = (path, to) => {
    const known = pos[0] !== null && pos[1] !== null;
    const next = to.map((v, i) => v ?? pos[i]);
    const point = next.map(v => v ?? 0);
    if (known) add(path, last ?? pos.map(v => v ?? 0), point);
    next.forEach((v, i) => { pos[i] = v; });
    last = point;
  };

  const arc = (to, words, clockwise) => {
    const [a, b, c] = {17: [0, 1, 2], 18: [2, 0, 1], 19: [1, 2, 0]}[plane];
    const letters = "IJK";
    if (pos[a] === null || pos[b] === null) return go(feed, to);
    const from = pos.map(v => v ?? 0);
    const end = to.map((v, i) => v ?? from[i]);
    let ca, cb;
    if (words.R !== undefined) {
      const r = words.R * unit, da = end[a] - from[a], db = end[b] - from[b], d = Math.hypot(da, db);
      if (!d) return go(feed, end);
      const h = Math.sqrt(Math.max(r * r - d * d / 4, 0)) * (clockwise ? -1 : 1) * Math.sign(r);
      ca = from[a] + da / 2 - db / d * h;
      cb = from[b] + db / 2 + da / d * h;
    } else {
      const centre = axis => {
        const word = words[letters[axis]];
        if (word === undefined) return from[axis];
        return arcAbsolute ? word * unit : from[axis] + word * unit;
      };
      ca = centre(a);
      cb = centre(b);
    }
    const start = Math.atan2(from[b] - cb, from[a] - ca);
    let sweep = Math.atan2(end[b] - cb, end[a] - ca) - start;
    if (clockwise) { while (sweep >= -1e-6) sweep -= 2 * Math.PI; }
    else { while (sweep <= 1e-6) sweep += 2 * Math.PI; }
    const turns = Math.min(Math.max(words.P ?? 1, 1), 1000);
    sweep += (turns - 1) * 2 * Math.PI * (clockwise ? -1 : 1);
    const r0 = Math.hypot(from[a] - ca, from[b] - cb), r1 = Math.hypot(end[a] - ca, end[b] - cb);
    const steps = Math.max(2, Math.ceil(Math.abs(sweep) / (Math.PI / 36)));
    for (let i = 1; i <= steps; i++) {
      const t = i / steps, angle = start + sweep * t, r = r0 + (r1 - r0) * t;
      const p = [0, 0, 0];
      p[a] = i === steps ? end[a] : ca + r * Math.cos(angle);
      p[b] = i === steps ? end[b] : cb + r * Math.sin(angle);
      p[c] = from[c] + (end[c] - from[c]) * t;
      go(feed, p);
    }
  };

  const drill = (words, to) => {
    const oldZ = pos[2] ?? 0;
    if (words.R !== undefined) cycleR = words.R * unit + (absolute ? 0 : oldZ);
    if (words.Z !== undefined) cycleZ = words.Z * unit + (absolute ? 0 : cycleR ?? oldZ);
    if (cycleR === null || cycleZ === null) return;
    if (words.L > 1) warnings.add("Repeated drilling cycles (L) are drawn once.");
    if (oldZ < cycleR) go(rapid, [null, null, cycleR]);
    go(rapid, [to[0], to[1], null]);
    go(rapid, [null, null, cycleR]);
    go(feed, [null, null, cycleZ]);
    go(rapid, [null, null, toInitial ? Math.max(oldZ, cycleR) : cycleR]);
  };

  for (const raw of text.split(/\r?\n/)) {
    const line = raw.replace(/\([^)]*\)|;.*/g, "").replace(/\s+/g, "").toUpperCase().replace(/^\//, "");
    if (!line || line === "%") continue;
    if (/[#\[]|^(N\d+)?O/.test(line)) {
      warnings.add("Variables, expressions, loops and subroutines are not followed.");
      continue;
    }
    const words = {}, codes = [], ms = [];
    for (const [, letter, number] of line.matchAll(/([A-Z])([+-]?(?:\d+\.?\d*|\.\d+))/g)) {
      const value = Number(number);
      if (letter === "G") codes.push(value);
      else if (letter === "M") ms.push(value);
      else words[letter] = value;
    }
    let skip = false;
    for (const g of codes) {
      if ([0, 1, 2, 3, 73, 81, 82, 83, 85, 89].includes(g)) motion = g;
      else if (g === 80) motion = null;
      else if (g === 90 || g === 91) absolute = g === 90;
      else if (g === 90.1 || g === 91.1) arcAbsolute = g === 90.1;
      else if (g === 17 || g === 18 || g === 19) plane = g;
      else if (g === 20 || g === 21) unit = g === 20 ? 25.4 : 1;
      else if (g === 98 || g === 99) toInitial = g === 98;
      else if (g === 4) skip = true;
      else if (g === 41 || g === 42) warnings.add("Cutter compensation is not applied.");
      else if (g >= 55 && g < 60) warnings.add("Only the current work offset is used.");
      else if (g === 10 || (g >= 92 && g < 93)) {
        skip = true;
        warnings.add("The program changes the offsets (G10 or G92), so positions may be wrong.");
      } else if ([28, 30, 53].includes(g)) {
        skip = true;
        warnings.add("Moves to machine positions (G28, G30, G53) are not drawn.");
      } else if (g === 33 || g === 76 || (g >= 38 && g < 39)) {
        skip = true;
        warnings.add("Threading and probing moves are not drawn.");
      }
    }
    const axes = ["X", "Y", "Z"].some(l => words[l] !== undefined);
    const circle = (motion === 2 || motion === 3) && ["I", "J", "K"].some(l => words[l] !== undefined);
    const cycle = motion >= 73;
    if (!skip && motion !== null && (axes || circle || (cycle && words.R !== undefined))) {
      const to = ["X", "Y", "Z"].map((l, i) =>
        words[l] === undefined ? null : words[l] * unit + (absolute ? 0 : pos[i] ?? 0));
      if (motion === 0) go(rapid, to);
      else if (motion === 1) go(feed, to);
      else if (motion === 2 || motion === 3) arc(to, words, motion === 2);
      else drill(words, to);
    }
    if (ms.includes(2) || ms.includes(30)) break;
  }
  close(rapid);
  close(feed);
  const measured = box => box[0][0] === Infinity ? null : box;
  return {rapid, feed, cuts: measured(cuts), all: measured(all), warnings: [...warnings]};
}

// The corners of a box, to find where it lands on the machine.
function corners(box) {
  return [0, 1, 2, 3, 4, 5, 6, 7].map(n => box.map((range, i) => range[(n >> i) & 1]));
}

// Where a program's point is on the machine, as LinuxCNC applies its offsets.
function toMachine(p, offsets) {
  if (!offsets) return p;
  const {g5x, g92, tool, rotation} = offsets;
  const x = p[0] + g92[0], y = p[1] + g92[1], a = rotation * Math.PI / 180;
  return [x * Math.cos(a) - y * Math.sin(a) + g5x[0] + tool[0],
          x * Math.sin(a) + y * Math.cos(a) + g5x[1] + tool[1],
          p[2] + g92[2] + g5x[2] + tool[2]];
}

// [[min, max] for X, Y, Z] over the given paths, or null if they are empty.
function extents(...paths) {
  const box = [0, 1, 2].map(() => [Infinity, -Infinity]);
  for (const path of paths)
    for (const p of path)
      if (p) box.forEach((r, i) => { r[0] = Math.min(r[0], p[i]); r[1] = Math.max(r[1], p[i]); });
  return box[0][0] === Infinity ? null : box;
}
