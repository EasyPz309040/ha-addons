// 3D view of the tool position: travel box, axes, tool and trail, drawn on a
// canvas with an orthographic projection. Drag to rotate, wheel to zoom.
// The operator stands at the X = 0 end with home at the near right: +X points
// away, +Y to the left and +Z up. "side" looks from the right.
const FRONT = Math.PI / 2;
const VIEWS = {iso: [FRONT - 0.6, 0.6], top: [FRONT, Math.PI / 2], front: [FRONT, 0], side: [0, 0]};

function createView(canvas) {
  const ctx = canvas.getContext("2d");
  let [yaw, pitch] = VIEWS.iso, zoom = 1, drag = null;
  let limits = [[0, 300], [0, 300], [-100, 0]], trail = [], tool = null, job = null;

  function draw() {
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = window.devicePixelRatio || 1;
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    ctx.scale(dpr, dpr);
    const css = getComputedStyle(document.documentElement);
    const colour = name => css.getPropertyValue(name).trim();

    const [[x0, x1], [y0, y1], [z0, z1]] = limits;
    const tx = x1 - x0, ty = y1 - y0, tz = z1 - z0;
    const mid = [(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2];
    const scale = zoom * 0.85 * Math.min(w, h) / Math.hypot(tx, ty, tz);
    const project = p => {
      const x = p[0] - mid[0], y = p[1] - mid[1], z = p[2] - mid[2];
      const rx = x * Math.cos(yaw) - y * Math.sin(yaw);
      const ry = x * Math.sin(yaw) + y * Math.cos(yaw);
      return [w / 2 + rx * scale, h / 2 - (z * Math.cos(pitch) + ry * Math.sin(pitch)) * scale];
    };
    const line = (points, style, width = 1, dash = []) => {
      ctx.beginPath();
      let pen = false;
      for (const p of points) {
        if (!p) { pen = false; continue; }  // a gap in the trail
        const [sx, sy] = project(p);
        pen ? ctx.lineTo(sx, sy) : ctx.moveTo(sx, sy);
        pen = true;
      }
      ctx.strokeStyle = style;
      ctx.lineWidth = width;
      ctx.setLineDash(dash);
      ctx.stroke();
    };

    const rect = z => [[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z], [x0, y0, z]];
    line(rect(z1), colour("--muted"), 1, [4, 4]);
    line(rect(z0), colour("--muted"), 1, [4, 4]);
    for (const [x, y] of [[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
      line([[x, y, z1], [x, y, z0]], colour("--muted"), 1, [4, 4]);

    const length = Math.min(tx, ty) / 4;
    ctx.font = "bold 13px system-ui, sans-serif";
    [["X", "#e5484d", [length, 0, 0]], ["Y", "#30a46c", [0, length, 0]], ["Z", "#3b82f6", [0, 0, length]]]
      .forEach(([name, style, end]) => {
        line([[0, 0, 0], end], style, 2);
        const [sx, sy] = project(end);
        ctx.fillStyle = style;
        ctx.fillText(name, sx + 4, sy - 4);
      });

    // The size of each axis, written beside one edge of the box.
    ctx.font = "12px system-ui, sans-serif";
    ctx.fillStyle = colour("--text");
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    const [cx, cy] = project(mid);
    for (const [text, at] of [[`X ${tx} mm`, [mid[0], y0, z0]], [`Y ${ty} mm`, [x0, mid[1], z0]],
                              [`Z ${tz} mm`, [x0, y0, mid[2]]]]) {
      const [sx, sy] = project(at), away = Math.hypot(sx - cx, sy - cy);
      if (away < 1) continue;  // this axis points straight at the viewer
      ctx.fillText(text, sx + (sx - cx) / away * 34, sy + (sy - cy) / away * 16);
    }
    ctx.textAlign = "start";
    ctx.textBaseline = "alphabetic";

    if (job) {  // a file's path in place of the live trail and tool
      line(job.rapid, "#f59e0b", 1, [3, 4]);
      line(job.feed, "#38bdf8", 1.5);
      return;
    }
    line(trail, "#38bdf8", 2);

    if (tool) {
      const [x, y, z] = tool, r = length / 8, top = z + length / 2;
      line([[x, y, z0], [x, y, z]], "#f59e0b", 1, [2, 4]);  // drop line to the floor
      const ring = Array.from({length: 17}, (_, i) =>
        [x + r * Math.cos(i * Math.PI / 8), y + r * Math.sin(i * Math.PI / 8), top]);
      line(ring, "#f59e0b", 2);
      for (let i = 0; i < 16; i += 2) line([ring[i], tool], "#f59e0b", 1.5);
    }
  }

  canvas.addEventListener("pointerdown", e => {
    drag = [e.clientX, e.clientY];
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener("pointermove", e => {
    if (!drag) return;
    yaw += (e.clientX - drag[0]) * 0.01;
    pitch = Math.max(0, Math.min(Math.PI / 2, pitch + (e.clientY - drag[1]) * 0.01));
    drag = [e.clientX, e.clientY];
    draw();
  });
  for (const type of ["pointerup", "pointercancel"])
    canvas.addEventListener(type, () => { drag = null; });
  canvas.addEventListener("wheel", e => {
    e.preventDefault();
    zoom = Math.max(0.3, Math.min(8, zoom * (e.deltaY < 0 ? 1.15 : 1 / 1.15)));
    draw();
  }, {passive: false});
  window.addEventListener("resize", draw);

  return {
    update(newLimits, points, reset, position) {
      limits = newLimits;
      if (reset) trail = [];
      for (const p of points) trail.push(p);
      if (trail.length > 20000) trail.splice(0, trail.length - 20000);
      tool = position;
      draw();
    },
    preview(paths) { job = paths; draw(); },
    look(name) { [yaw, pitch] = VIEWS[name]; zoom = 1; draw(); },
  };
}
