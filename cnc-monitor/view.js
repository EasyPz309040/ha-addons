// 3D view of the tool position: travel box, axes, tool and trail, drawn on a
// canvas with an orthographic projection. Drag to rotate, wheel to zoom.
const VIEWS = {iso: [-0.6, 0.6], top: [0, Math.PI / 2], front: [0, 0], side: [-Math.PI / 2, 0]};

function createView(canvas) {
  const ctx = canvas.getContext("2d");
  let [yaw, pitch] = VIEWS.iso, zoom = 1, drag = null;
  let travel = [300, 300, 100], trail = [], tool = null;

  function draw() {
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = window.devicePixelRatio || 1;
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    ctx.scale(dpr, dpr);
    const css = getComputedStyle(document.documentElement);
    const colour = name => css.getPropertyValue(name).trim();

    // X and Y run from 0 upwards, Z from 0 downwards.
    const [tx, ty, tz] = travel, mid = [tx / 2, ty / 2, -tz / 2];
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

    const rect = z => [[0, 0, z], [tx, 0, z], [tx, ty, z], [0, ty, z], [0, 0, z]];
    line(rect(0), colour("--muted"), 1, [4, 4]);
    line(rect(-tz), colour("--muted"), 1, [4, 4]);
    for (const [x, y] of [[0, 0], [tx, 0], [tx, ty], [0, ty]])
      line([[x, y, 0], [x, y, -tz]], colour("--muted"), 1, [4, 4]);

    const length = Math.min(tx, ty) / 4;
    ctx.font = "bold 13px system-ui, sans-serif";
    [["X", "#e5484d", [length, 0, 0]], ["Y", "#30a46c", [0, length, 0]], ["Z", "#3b82f6", [0, 0, length]]]
      .forEach(([name, style, end]) => {
        line([[0, 0, 0], end], style, 2);
        const [sx, sy] = project(end);
        ctx.fillStyle = style;
        ctx.fillText(name, sx + 4, sy - 4);
      });

    line(trail, "#38bdf8", 2);

    if (tool) {
      const [x, y, z] = tool, r = length / 8, top = z + length / 2;
      line([[x, y, -tz], [x, y, z]], "#f59e0b", 1, [2, 4]);  // drop line to the floor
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
    update(newTravel, points, reset, position) {
      travel = newTravel;
      if (reset) trail = [];
      for (const p of points) trail.push(p);
      if (trail.length > 20000) trail.splice(0, trail.length - 20000);
      tool = position;
      draw();
    },
    look(name) { [yaw, pitch] = VIEWS[name]; zoom = 1; draw(); },
  };
}
