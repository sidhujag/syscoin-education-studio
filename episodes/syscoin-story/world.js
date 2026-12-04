// A fixed optical model, seen from a moving camera. Positions, surfaces and annotations
// all derive from scroll position. No clock or random state is needed to replay a frame.
(() => {
  "use strict";
  const TAU = Math.PI * 2,
    clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v)),
    mix = (a, b, t) => a + (b - a) * t;
  const smooth = (t) => clamp(t) ** 2 * (3 - 2 * clamp(t)),
    fade = (x, a, b) => smooth((x - a) / (b - a)),
    pulse = (x, a, b, c, d) => fade(x, a, b) * (1 - fade(x, c, d));
  const V = (x, y, z) => [x, y, z],
    sub = (a, b) => a.map((v, i) => v - b[i]),
    lerp = (a, b, t) => a.map((v, i) => mix(v, b[i], t)),
    unit = (a) => {
      const m = Math.hypot(...a) || 1;
      return a.map((v) => v / m);
    };
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const dot = (a, b) => a.reduce((t, v, i) => t + v * b[i], 0),
    rgb = (v) => "rgb(" + v.map((x) => Math.round(clamp(x, 0, 255))).join(",") + ")";
  const knots = [
    // center x, relative size, pitch, yaw, camera roll, axial separation
    [0.716, 1.04, 0.4, -0.42, -0.135, 0.5],
    [0.745, 1.12, 0.55, 0.03, -0.045, 0.75],
    [0.314, 0.88, 0.34, 0.48, 0.09, 0.83],
    [0.735, 0.9, 0.32, 0.88, -0.02, 0.44],
    [0.738, 0.95, 0.33, 1.5, -0.13, 0.53],
    [0.315, 0.92, 0.43, 1.9, 0.035, 0.66],
    [0.727, 0.9, 0.42, 2.52, -0.04, 0.77],
    [0.32, 0.91, 0.49, 2.98, 0.065, 0.68],
    [0.724, 0.92, 0.57, 3.46, -0.1, 0.62],
    [0.738, 1.07, 0.38, 4.13, -0.135, 0.53],
    [0.715, 1.05, 0.43, 4.48, -0.08, 0.5],
  ];
  const atmos = [
    [10, 20, 24],
    [19, 28, 36],
    [14, 40, 45],
    [27, 25, 30],
    [33, 26, 24],
    [15, 42, 39],
    [20, 32, 46],
    [29, 30, 38],
    [20, 32, 40],
    [12, 26, 28],
    [10, 23, 28],
  ];
  const bronze = [183, 104, 60],
    silver = [170, 192, 185],
    steel = [81, 114, 128],
    black = [42, 59, 65],
    teal = [78, 167, 152],
    coral = [254, 142, 79],
    cream = [244, 232, 197];
  const light = unit([-0.55, 0.81, 0.75]),
    fill = unit([0.74, 0.1, -0.64]);
  const ringShape = [
    [1.0, -0.44],
    [1.025, -0.27],
    [1.025, 0.2],
    [1.0, 0.44],
    [0.91, 0.5],
    [0.72, 0.5],
    [0.66, 0.33],
    [0.66, -0.3],
    [0.72, -0.48],
  ];
  const trig = Array.from({ length: 65 }, (_, i) => [Math.cos((i / 64) * TAU), Math.sin((i / 64) * TAU)]);
  let grain = null,
    lastSize = "";
  function grainPattern(c) {
    if (grain) return grain;
    const tile = document.createElement("canvas");
    tile.width = 128;
    tile.height = 128;
    const tc = tile.getContext("2d"),
      d = tc.createImageData(128, 128);
    let seed = 35383;
    for (let i = 0; i < d.data.length; i += 4) {
      seed = (1664525 * seed + 1013904223) >>> 0;
      const g = seed % 255;
      d.data[i] = d.data[i + 1] = d.data[i + 2] = g;
      d.data[i + 3] = 6;
    }
    tc.putImageData(d, 0, 0);
    grain = c.createPattern(tile, "repeat");
    return grain;
  }
  window.syscoinWorld = (canvas, pos, mobile) => {
    const r = canvas.getBoundingClientRect(),
      w = r.width,
      h = r.height;
    if (w < 1 || h < 1) return;
    const dpr = Math.min(devicePixelRatio || 1, 1.75),
      size = w + "," + h + "," + dpr;
    if (lastSize !== size) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      lastSize = size;
    }
    const c = canvas.getContext("2d", { alpha: false });
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    const i = Math.min(9, Math.floor(pos)),
      f = pos - i,
      k0 = knots[i],
      k1 = knots[i + 1];
    // Pan to the opposite side only as the caption crosses over. Geometry remains
    // live during reading: separation, rotation, depth and highlight move throughout.
    const pan = fade(f, 0.7, 1),
      q = knots[i].map((v, j) => mix(v, k1[j], j === 0 ? pan : smooth(f)));
    const cx = w * (mobile ? 0.508 : q[0]),
      cy = h * (mobile ? (h < 675 ? 0.665 : 0.645) : 0.526);
    const stageFocus =
      1 + 0.15 * pulse(pos, 1.73, 2.05, 2.7, 3.0) + 0.22 * pulse(pos, 4.73, 5.05, 5.75, 6.02);
    const scale =
      (mobile ? Math.min(w * 0.182, h * (w > 650 ? 0.157 : 0.127)) : Math.min(w * 0.099, h * 0.178)) *
      q[1] *
      stageFocus;
    const yaw = q[3] + 0.17 * f,
      pitch = q[2],
      roll = q[4],
      cs = Math.cos(yaw),
      ss = Math.sin(yaw),
      ct = Math.cos(pitch),
      st = Math.sin(pitch),
      cr = Math.cos(roll),
      sr = Math.sin(roll);
    const view = unit([ss * ct, st, cs * ct]);
    const plane = (x, y, z) => V(x * cs + z * ss, y, -x * ss + z * cs);
    const bg = lerp(atmos[i], atmos[i + 1], pan),
      background = c.createRadialGradient(cx, cy, 0, cx, cy, Math.max(w * 0.76, h * 0.9));
    background.addColorStop(0, rgb(bg.map((v) => v * 1.7)));
    background.addColorStop(0.5, rgb(bg));
    background.addColorStop(1, rgb(bg.map((v) => v * 0.47)));
    c.fillStyle = background;
    c.fillRect(0, 0, w, h);
    const backGlow = c.createRadialGradient(cx, cy + scale * 0.16, 0, cx, cy + scale * 0.16, scale * 2.55);
    backGlow.addColorStop(0, "rgba(176,219,194,.18)");
    backGlow.addColorStop(0.56, "rgba(102,171,158,.07)");
    backGlow.addColorStop(1, "rgba(0,0,0,0)");
    c.fillStyle = backGlow;
    c.fillRect(0, 0, w, h);
    function project(a) {
      const dx = a[0] * cs - a[2] * ss,
        dz = a[0] * ss + a[2] * cs,
        yy = a[1] * ct - dz * st,
        depth = a[1] * st + dz * ct,
        p = 8.6 / (8.6 - depth);
      return [cx + (dx * cr - yy * sr) * scale * p, cy - (yy * cr + dx * sr) * scale * p, depth];
    }
    const parts = [];
    function face(points, base, opt = {}) {
      const normal = unit(cross(sub(points[1], points[0]), sub(points[2], points[0]))),
        n = dot(normal, view) < 0 ? normal.map((v) => -v) : normal;
      const fit = clamp(dot(n, light)),
        secondary = clamp(dot(n, fill)),
        sight = clamp(dot(n, view));
      const reflect = n.map((v, j) => 2 * sight * v - view[j]);
      const spec = clamp(dot(reflect, light)) ** 13;
      const band = (0.5 + 0.5 * Math.cos(reflect[0] * 4.5 + reflect[1] * 2.2 - reflect[2] * 2.1)) ** 4;
      const ratio = 0.3 + 0.62 * fit + 0.14 * secondary + 0.17 * band,
        fres = (1 - sight) ** 3;
      const color = base.map(
        (v, j) =>
          v * ratio +
          (opt.gloss === false ? 0 : 105 * spec + 27 * band + 30 * fres) +
          (j === 2 ? 10 * secondary : 0)
      );
      const xy = points.map(project),
        z = xy.reduce((sum, v) => sum + v[2], 0) / xy.length;
      parts.push({ type: 0, xy, z, color: rgb(color), opacity: opt.alpha ?? 1 });
    }
    function segment(points, color, width = 1, opacity = 1, bias = 0.014) {
      if (opacity < 0.005) return;
      const xy = points.map(project),
        z = xy.reduce((a, p) => a + p[2], 0) / xy.length + bias;
      parts.push({ type: 1, xy, z, color, width, opacity });
    }
    function lamp(point, color, brightness = 1, diam = 0.09) {
      if (brightness < 0.005) return;
      const xy = project(point);
      parts.push({
        type: 2,
        xy,
        z: xy[2] + 0.035,
        color,
        opacity: brightness,
        size: Math.max(2, (diam * scale * 8.6) / (8.6 - xy[2])),
      });
    }
    function ring(center, rad, thick, base, clock, alpha = 1, detail = true) {
      if (alpha < 0.015) return;
      const ct0 = Math.cos(clock),
        st0 = Math.sin(clock),
        node = (j, k) => {
          const tr = trig[k],
            wx = tr[0] * ct0 - tr[1] * st0,
            wz = tr[1] * ct0 + tr[0] * st0;
          const g = ringShape[j];
          return [center[0] + rad * g[0] * wx, center[1] + thick * g[1], center[2] + rad * g[0] * wz];
        };
      for (let j = 0; j < ringShape.length; j++) {
        const nj = (j + 1) % ringShape.length;
        const material = j === 4 ? base.map((v) => v * 1.06) : j === 6 ? base.map((v) => v * 0.57) : base;
        for (let n = 0; n < 64; n++) {
          const shade = j === 1 && n % 4 < 2 ? 0.93 : 1;
          face(
            [node(j, n), node(j, n + 1), node(nj, n + 1), node(nj, n)],
            shade === 1 ? material : material.map((v) => v * shade),
            { alpha }
          );
        }
      }
      if (!detail) return;
      for (let n = 0; n < 64; n++) {
        const ang = (n / 64) * TAU + clock,
          co = Math.cos(ang),
          si = Math.sin(ang),
          height = center[1] + thick * 0.515;
        const R = n % 8 === 0 ? 0.78 : n % 2 === 0 ? 0.84 : 0.865;
        segment(
          [
            [center[0] + rad * R * co, height, center[2] + rad * R * si],
            [center[0] + rad * 0.91 * co, height, center[2] + rad * 0.91 * si],
          ],
          n % 8 === 0 ? "#f4dcb6" : "#152c32",
          n % 8 === 0 ? 1.6 : 1,
          alpha * 0.91
        );
      }
    }
    function box(center, dim, base, angle = 0, alpha = 1) {
      if (alpha < 0.01) return;
      const cos = Math.cos(angle),
        sin = Math.sin(angle);
      const nodes = [
        [-1, -1, -1],
        [1, -1, -1],
        [1, 1, -1],
        [-1, 1, -1],
        [-1, -1, 1],
        [1, -1, 1],
        [1, 1, 1],
        [-1, 1, 1],
      ].map(([a, b, d]) => [
        center[0] + a * dim[0] * 0.5 * cos - d * dim[2] * 0.5 * sin,
        center[1] + b * dim[1] * 0.5,
        center[2] + a * dim[0] * 0.5 * sin + d * dim[2] * 0.5 * cos,
      ]);
      for (const ix of [
        [0, 1, 2, 3],
        [4, 5, 6, 7],
        [1, 5, 6, 2],
        [0, 4, 7, 3],
        [2, 6, 7, 3],
        [0, 4, 5, 1],
      ])
        face(
          ix.map((j) => nodes[j]),
          base,
          { alpha }
        );
    }
    function orb(center, radius, base, alpha = 1) {
      if (alpha < 0.012) return;
      const at = (a, b) => [
        center[0] + Math.cos(a) * Math.cos(b) * radius,
        center[1] + Math.sin(b) * radius,
        center[2] + Math.sin(a) * Math.cos(b) * radius,
      ];
      for (let n = 0; n < 22; n++)
        for (let j = 0; j < 10; j++) {
          const a = (n / 22) * TAU,
            b = (j / 10 - 0.5) * Math.PI;
          face(
            [at(a, b), at(a + TAU / 22, b), at(a + TAU / 22, b + Math.PI / 10), at(a, b + Math.PI / 10)],
            base,
            { alpha }
          );
        }
    }
    function arc(y, rad, a, b, col, alpha, width = 1) {
      const n = 34;
      for (let j = 0; j < n; j++) {
        const t = mix(a, b, j / n),
          u = mix(a, b, (j + 1) / n);
        segment(
          [
            [rad * Math.cos(t), y, rad * Math.sin(t)],
            [rad * Math.cos(u), y, rad * Math.sin(u)],
          ],
          col,
          width,
          alpha
        );
      }
    }
    function route(a, b, bend, color, alpha, start, end, progress = 1) {
      const point = (u) => {
        const p = lerp(a, b, u),
          curve = Math.sin(Math.PI * u);
        return p.map((v, j) => v + bend[j] * curve);
      };
      if (alpha < 0.008) return point;
      let prev = point(start),
        count = 24;
      for (let j = 1; j <= count; j++) {
        const u = mix(start, end, j / count),
          p = point(u);
        segment(
          [prev, p],
          u <= progress ? color : "#6a8e89",
          u <= progress ? 2 : 1,
          alpha * (u <= progress ? 1 : 0.55)
        );
        prev = p;
      }
      lamp(point(clamp(progress, start, end)), color, alpha, 0.06);
      return point;
    }
    // A single four-ring instrument stays in view. Each transition alters its spacing,
    // camera orientation, light and the position of the same packet inside it.
    const evidence = pulse(pos, 1.4, 1.95, 2.63, 3.1),
      comparison = pulse(pos, 2.7, 3.0, 3.74, 4.04);
    const mining = pulse(pos, 3.71, 4.02, 4.72, 5.04),
      locking = pulse(pos, 4.7, 5.02, 5.7, 6.0);
    const settlement = pulse(pos, 5.71, 6.02, 6.65, 7.03),
      archive = pulse(pos, 6.75, 7.02, 7.73, 8.06),
      quantum = pulse(pos, 7.72, 8.02, 8.72, 9.1);
    const lower = pulse(pos, 3.8, 4.35, 5.55, 6.0),
      open = pulse(pos, 0.04, 0.88, 1.5, 2.2);
    const reveal = Math.max(evidence, comparison, mining, locking, settlement, archive, quantum);
    const stackAlpha = mix(1, 0.022, smooth(reveal));
    const ys = [1.59, 0.51, -0.55, -1.67].map(
      (mult, j) => mult * q[5] + (j === 0 ? 0.55 * open : 0) + 0.1 * lower
    );
    const rads = [1.35, 1.48, 1.64, 1.42],
      bases = [silver, steel, bronze, black];
    const pale = "#b3f2d9",
      amber = "#ffab72",
      blue = "#8bb8e1";
    for (let j = 3; j >= 0; j--) {
      const clock = pos * (0.28 + j * 0.047) + j * 0.78;
      const opened = plane(
        (j % 2 === 0 ? 1 : -1) * reveal * (1.78 - 0.15 * j),
        ys[j] + (j < 2 ? 1 : -1) * reveal * 0.64,
        -reveal * (1.25 + j * 0.28)
      );
      const shellRadius = rads[j] * (1 + reveal * 0.19);
      ring(opened, shellRadius, j === 2 ? 0.42 : 0.35, bases[j], clock, stackAlpha);
      if (reveal < 0.95)
        arc(
          ys[j] + 0.18,
          rads[j] * 0.68,
          clock + 0.3,
          clock + 2.8,
          j === 2 ? amber : pale,
          stackAlpha * 0.85,
          1.4
        );
    }
    // The glowing core is the application record. The axial shaft is visible through
    // the same bore when the camera rotates below or above it.
    const beadHeight = mix(0.96, 1.4, open) + 0.1 * Math.sin(pos * 1.6),
      bead = V(0.05, beadHeight, 0.1);
    orb(bead, 0.205, coral, stackAlpha);
    for (let j = 0; j < 12; j++) {
      const a = (j / 12) * TAU,
        rad = 0.35;
      segment(
        [
          [rad * Math.cos(a), ys[3] + 0.03, rad * Math.sin(a)],
          [rad * Math.cos(a), beadHeight - 0.12, rad * Math.sin(a)],
        ],
        j % 3 === 0 ? amber : "#99b9b7",
        j % 3 === 0 ? 1.5 : 1,
        stackAlpha * (j % 3 === 0 ? 0.65 : 0.24)
      );
    }
    if (evidence > 0.005) {
      const s = fade(pos, 1.62, 2.56),
        compact = fade(pos, 2.31, 2.63),
        split = plane(0, 1.23, 0),
        destCore = plane(-1.26, -0.52, 0.27),
        destG = plane(1.37, -0.42, 0.31);
      const corePath = route(split, destCore, V(-0.16, 0.55, 0.65), amber, evidence, 0, 1, s),
        gPath = route(split, destG, V(0.3, 0.42, -0.55), pale, evidence, 0, 1, s);
      for (let j = 0; j < 3; j++) {
        const u = clamp(s * 1.34 - j * 0.17, 0.04, 1),
          l = corePath(u),
          r = gPath(u);
        l[1] += j * 0.14;
        r[1] += j * 0.09;
        box(l, [0.94, 0.13, 0.72], silver, -yaw + 0.3 + s * 0.32, evidence);
        box(
          r,
          [mix(0.94, 0.23, compact), mix(0.13, 0.075, compact), mix(0.72, 0.17, compact)],
          lerp(silver, teal, compact),
          -yaw + 0.3 + s * 0.32,
          evidence
        );
        for (let a = 0; a < 5; a++)
          segment(
            [
              [l[0] - 0.2 + a * 0.08, l[1] + 0.065, l[2] - 0.18],
              [l[0] - 0.2 + a * 0.08, l[1] + 0.065, l[2] + 0.18],
            ],
            "#617f7c",
            1,
            evidence
          );
      }
      lamp(destCore, amber, evidence, 0.09);
      lamp(destG, pale, evidence, 0.09);
    }
    if (comparison > 0.005) {
      const sep = fade(pos, 2.74, 3.64),
        rotate = 0.72 - yaw;
      const baseX = -0.94,
        otherX = 1.05;
      ring(plane(baseX, -0.1, 0.1), 0.78, 0.67, silver, rotate, comparison);
      for (let j = 0; j < 9; j++) {
        const k = j - 4,
          hh = k * (0.052 + sep * 0.235);
        ring(plane(otherX, hh, 0.08), 0.57, 0.07, bronze, rotate + j * 0.04, comparison, false);
      }
      route(
        plane(baseX, -0.72, 0),
        plane(otherX, -1.32, 0),
        plane(0, -0.28, -0.5),
        pale,
        comparison * 0.65,
        0,
        1,
        sep
      );
    }
    if (mining > 0.005) {
      const t = fade(pos, 3.86, 4.63),
        root = plane(0, 0.77, 0),
        a = plane(-1.45, -0.55, 0.32),
        b = plane(1.45, -0.55, 0.32);
      ring(root, 0.61, 0.25, bronze, 0.22, mining);
      orb(plane(0, 0.91, 0), 0.19, coral, mining);
      route(root, a, V(-0.18, 0.25, 0.54), amber, mining, 0, 1, t);
      route(root, b, V(0.16, -0.45, -0.38), blue, mining, 0, 1, t);
      box(a, [0.49, 0.4, 0.49], bronze, 0.5, mining);
      box(b, [0.46, 0.38, 0.46], steel, 0.7, mining);
    }
    if (locking > 0.005) {
      const lock = fade(pos, 5.12, 5.66),
        a = plane(-1.74, -0.59, 0.04),
        b = plane(-0.91, -0.35, 0.05),
        d = plane(-0.08, -0.12, 0),
        win = plane(0.86, 0.54, 0.14),
        lose = plane(0.86, -0.7, 0.12);
      for (const [l, r, col] of [
        [a, b, pale],
        [b, d, pale],
        [d, win, amber],
        [d, lose, "#80919c"],
      ])
        route(l, r, V(0, 0.04, 0), col, locking * (r === lose ? 1 - 0.72 * lock : 1), 0, 1, 1);
      [a, b, d, win, lose].forEach((node, j) =>
        box(
          node,
          [0.35, 0.31, 0.35],
          j === 3 ? bronze : steel,
          0.25 + j * 0.23,
          locking * (j === 4 ? 1 - 0.72 * lock : 1)
        )
      );
      const tip = plane(1.66, 0.91, 0.13);
      route(win, tip, plane(0, 0.03, 0), pale, locking * fade(lock, 0.39, 0.71), 0, 1, fade(lock, 0.5, 1));
      box(tip, [0.25, 0.24, 0.25], silver, 0.42, locking * fade(lock, 0.57, 0.94));
      for (let j = 0; j < 12; j++) {
        const angle = (TAU * j) / 12,
          tip = V(win[0] + 0.53 * Math.cos(angle), win[1] + 0.03, win[2] + 0.53 * Math.sin(angle));
        lamp(tip, amber, locking * fade(lock, 0.02 + j * 0.052, 0.22 + j * 0.052), 0.037);
      }
    }
    if (settlement > 0.005) {
      const s = fade(pos, 5.76, 6.67),
        a = plane(-1.19, 0.92, -0.15),
        b = plane(0, -0.03, 0.25),
        d = plane(1.23, -0.93, 0.1);
      route(a, b, V(0.19, 0.12, 0.86), pale, settlement, 0, 1, clamp(s * 2));
      route(b, d, V(0.24, 0.2, -0.75), amber, settlement, 0, 1, clamp(s * 2 - 1));
      for (const [j, pt] of [a, b, d].entries()) {
        ring(pt, 0.56 - j * 0.045, 0.15, [silver, teal, bronze][j], pos * 0.3, settlement, false);
        lamp(V(pt[0], pt[1] + 0.17, pt[2]), j === 2 ? amber : pale, settlement, 0.086);
      }
    }
    if (archive > 0.005) {
      const loss = fade(pos, 7.18, 7.7),
        a = plane(-1.11, -0.18, 0.18),
        b = plane(1.09, 0.02, 0.2);
      for (let j = 0; j < 6; j++) {
        const ghost = 1 - loss * 0.94,
          pt = V(a[0], a[1] + j * 0.115, a[2] + loss * j * 0.08);
        box(pt, [0.88, 0.087, 0.65], j % 2 ? silver : steel, 0.48, archive * ghost);
      }
      box(b, [0.36, 0.24, 0.34], teal, 0.3, archive);
      lamp(V(b[0], 0.25, 0.14), pale, archive, 0.1);
      route(a, b, V(0, -0.5, 0.64), pale, archive * (1 - loss * 0.7), 0, 1, 1 - loss * 0.54);
    }
    if (quantum > 0.005) {
      const s = fade(pos, 7.9, 8.6),
        root = plane(0, 1.22, 0);
      orb(root, 0.24, silver, quantum);
      for (let j = 0; j < 7; j++) {
        const t = (j - 3) * 0.31,
          target = plane(Math.sin(t) * 1.85, -0.52, Math.cos(t) * 0.85 - 0.35),
          chosen = j === 3;
        route(
          root,
          target,
          V(0, -0.05, 0.12),
          chosen ? amber : pale,
          quantum * (chosen ? 1 : 0.37),
          0,
          1,
          s
        );
        box(target, [0.2, 0.19, 0.2], chosen ? coral : steel, t + 0.44, quantum);
      }
    }
    parts.sort((a, b) => a.z - b.z);
    function drawPart(p) {
      c.globalAlpha = p.opacity;
      if (p.type === 2) {
        const x = p.xy[0],
          y = p.xy[1],
          rad = p.size,
          g = c.createRadialGradient(x, y, 0, x, y, rad * 2.9);
        g.addColorStop(0, p.color);
        g.addColorStop(0.24, p.color + "a8");
        g.addColorStop(1, p.color + "00");
        c.fillStyle = g;
        c.fillRect(x - rad * 3, y - rad * 3, rad * 6, rad * 6);
        c.fillStyle = "#fff3d2";
        c.beginPath();
        c.arc(x, y, Math.max(0.8, rad * 0.26), 0, TAU);
        c.fill();
        return;
      }
      c.beginPath();
      p.xy.forEach((q, j) => (j ? c.lineTo(q[0], q[1]) : c.moveTo(q[0], q[1])));
      if (p.type === 0) {
        c.closePath();
        c.fillStyle = p.color;
        c.fill();
        c.strokeStyle = p.color;
        c.lineWidth = 0.53;
        c.stroke();
      } else {
        c.strokeStyle = p.color;
        c.lineWidth = p.width * (mobile ? 0.85 : 1);
        c.lineJoin = "round";
        c.lineCap = "round";
        c.stroke();
      }
    }
    parts.forEach(drawPart);
    c.globalAlpha = 1;
    // Screen-space marginalia stays outside the physical model. Its witnesses follow
    // the same camera projection and lead the reader to the exact feature in view.
    function leader(pt, where, label, value, opacity = 1) {
      if (opacity < 0.02) return;
      const p = project(pt);
      const unit = mobile ? Math.min(w * 0.085, h * 0.062) : Math.min(scale * 0.5, w * 0.054),
        baseX = cx + where[0] * unit,
        baseY = cy + where[1] * unit;
      const align = where[0] >= 0 ? "right" : "left",
        padding = mobile ? 10 : 14,
        font = mobile ? 10 : clamp(w * 0.01, 11, 16),
        headline = mobile ? 13 : clamp(w * 0.015, 17, 23);
      const tx = clamp(baseX, mobile ? padding : 22, w - (mobile ? padding : 22));
      const y = clamp(baseY, mobile ? h * 0.415 : h * 0.13, h * 0.88);
      c.save();
      c.globalAlpha = opacity;
      c.font = "600 " + font + "px Helvetica Neue, Arial, sans-serif";
      const lw = c.measureText(label).width;
      c.font = "600 " + headline + "px Helvetica Neue, Arial, sans-serif";
      const vw = c.measureText(value).width;
      const boxW = Math.max(lw, vw) + 14,
        startX = align === "right" ? tx - boxW : tx;
      const yTop = y - headline - 6,
        yBottom = y + font + 7;
      c.strokeStyle = "rgba(193,219,204,.58)";
      c.lineWidth = 0.8;
      c.beginPath();
      c.moveTo(p[0], p[1]);
      const edge = align === "right" ? startX : tx + boxW;
      c.lineTo(edge, (yTop + yBottom) / 2);
      c.stroke();
      c.fillStyle = "rgba(13,23,29,.83)";
      c.fillRect(startX, yTop, boxW, yBottom - yTop);
      c.textAlign = align;
      c.fillStyle = "#f2efdd";
      c.fillText(value, align === "right" ? tx - 7 : tx + 7, y);
      c.font = "600 " + font + "px Helvetica Neue, Arial, sans-serif";
      c.fillStyle = "#b6d2ca";
      c.fillText(label, align === "right" ? tx - 7 : tx + 7, y + font + 3);
      c.restore();
    }
    const alpha = i === 9 ? 1 : 1 - fade(f, 0.72, 0.98);
    if (i === 0) {
      leader(bead, [2.86, -3.11], "ONE APPLICATION TRANSACTION", "Genesis", alpha * 0.86);
    }
    if (i === 1) {
      leader(bead, [3.1, -3.0], "GENESIS BLOCK", "10,968", alpha);
      leader(V(0, ys[1], 0.23), [-3.0, 3.0], "EDGE BATCH", "10,436", alpha * fade(f, 0.1, 0.38));
    }
    if (i === 2) {
      leader(plane(-1.26, -0.52, 0.27), [-3.35, 3.0], "CORE · FULL PAYLOAD", "3 blobs", alpha);
      leader(
        plane(1.37, -0.42, 0.31),
        [3.45, -2.8],
        f < 0.47 ? "EARLIER GATEWAY RELAY" : "COMPACT GATEWAY RELAY",
        f < 0.47 ? "5,243,040 B" : "288 B",
        alpha
      );
      if (!mobile) leader(plane(0, 1.23, 0), [2.97, 3.23], "SAME WORKED PAYLOAD", "5 MiB", alpha * 0.9);
    }
    if (i === 3) {
      leader(plane(-0.94, -0.1, 0.1), [-3.28, 3.12], "zkSYS · 32 B OF IDs", "1 blob", alpha);
      leader(plane(1.05, 0.3, 0.08), [3.28, -2.84], "UPSTREAM · 288 B OF IDs", "9 blobs", alpha);
    }
    if (i === 4) {
      leader(plane(-1.45, -0.55, 0.32), [-3.27, 2.88], "SYSCOIN", "Target + commitment", alpha);
      leader(plane(1.45, -0.55, 0.32), [3.34, -2.85], "BITCOIN", "Active-chain lookup", alpha);
    }
    if (i === 5) {
      leader(
        plane(0.86, 0.54, 0.14),
        [3.1, -2.88],
        "CORE HISTORY",
        f < 0.29 ? "Candidates" : "Signed block",
        alpha
      );
      if (f > 0.53)
        leader(
          plane(1.66, 0.91, 0.13),
          [-3.14, 3.1],
          "ABOVE THE LAST LOCK",
          "Later chain tip",
          alpha * 0.86
        );
      else leader(plane(0.86, -0.7, 0.12), [-3.14, 3.1], "FORK CHOICE", "Other candidate", alpha * 0.86);
    }
    if (i === 6) {
      leader(plane(-1.19, 0.92, -0.15), [-3.08, -2.55], "GATEWAY EXECUTION BLOCK", "31,362", alpha);
      leader(plane(1.23, -0.93, 0.1), [3.3, 2.9], "NEVM · V8 TESTNET MOCK", "Batch 9,448", alpha);
    }
    if (i === 7) {
      leader(
        plane(-1.11, -0.18, 0.18),
        [-3.18, 2.73],
        "ARCHIVE",
        f < 0.46 ? "Copy retained" : "Copy removed",
        alpha
      );
      leader(plane(1.09, 0.02, 0.2), [3.15, -2.54], "GATEWAY REFERENCE", "Digest remains", alpha);
    }
    if (i === 8) {
      leader(plane(0, 1.22, 0), [3.05, -2.95], "AUTHENTICATES THE OPERATOR", "SLH-DSA identity", alpha);
      leader(plane(0, -0.52, 0.5), [-3.22, 3.03], "ONE SCHEDULED VOTE", "WOTS+ leaf", alpha);
    }
    if (i === 9) {
      leader(V(0, ys[2], 0), [3.0, 2.85], "VERIFY THE PUBLICATION", "Core history", alpha * 0.82);
    }
    c.fillStyle = grainPattern(c);
    c.fillRect(0, 0, w, h);
    c.globalAlpha = 1;
  };
})();
