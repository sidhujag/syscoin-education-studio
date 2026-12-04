// Each plate is drawn in the same 560 × 430 coordinate system. Capture time is deterministic.
(() => {
  "use strict";
  const paper = "#fff6df",
    ink = "#142638",
    navy = "#101d32",
    orange = "#ff946b",
    blue = "#284bac",
    mint = "#97efce",
    grey = "#576978";
  const themes = {
    ink: [paper, "#5b6e86", orange],
    night: ["#e7f4e9", "#526f78", mint],
    blue: [paper, "#718bd0", "#ffb788"],
    paper: [ink, "#9aaba8", blue],
    warm: ["#322821", "#b18f6f", "#873e29"],
  };
  const cap = (v) => Math.max(0, Math.min(1, v)),
    ease = (v) => 1 - (1 - cap(v)) ** 3;
  function art(canvas, scene, seconds, options, reduce) {
    const bounds = canvas.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    const pixel = Math.min(window.devicePixelRatio || 1, 2),
      w = Math.round(bounds.width * pixel),
      h = Math.round(bounds.height * pixel);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    const c = canvas.getContext("2d");
    const scale = Math.min(w / 560, h / 430);
    c.setTransform(1, 0, 0, 1, 0, 0);
    c.clearRect(0, 0, w, h);
    c.setTransform(scale, 0, 0, scale, (w - 560 * scale) / 2, (h - 430 * scale) / 2);
    c.lineJoin = "round";
    c.lineCap = "round";
    const [fg, hair, accent] = themes[document.body.dataset.theme] || themes.ink;
    const time = reduce ? 4 : Math.max(0, seconds),
      appear = ease(0.22 + time * 0.87),
      arrival = ease(0.08 + time * 0.63),
      track = cap(time / 2.15);
    const sway = reduce ? 0 : Math.sin(Math.min(time, 8.5) * 0.52) * 2.4;
    function path(points, fill = null, stroke = null, width = 1, close = false) {
      c.beginPath();
      c.moveTo(points[0][0], points[0][1]);
      for (let i = 1; i < points.length; i++) c.lineTo(points[i][0], points[i][1]);
      if (close) c.closePath();
      if (fill) {
        c.fillStyle = fill;
        c.fill();
      }
      if (stroke) {
        c.strokeStyle = stroke;
        c.lineWidth = width;
        c.stroke();
      }
    }
    function line(x, y, X, Y, color = hair, width = 1) {
      path(
        [
          [x, y],
          [X, Y],
        ],
        null,
        color,
        width
      );
    }
    function rect(x, y, width, height, fill, border, r = 0) {
      c.beginPath();
      c.roundRect(x, y, width, height, r);
      if (fill) {
        c.fillStyle = fill;
        c.fill();
      }
      if (border) {
        c.strokeStyle = border;
        c.lineWidth = 1.2;
        c.stroke();
      }
    }
    function circ(x, y, r, fill, stroke, width = 1) {
      c.beginPath();
      c.arc(x, y, r, 0, Math.PI * 2);
      if (fill) {
        c.fillStyle = fill;
        c.fill();
      }
      if (stroke) {
        c.strokeStyle = stroke;
        c.lineWidth = width;
        c.stroke();
      }
    }
    function text(x, y, value, size = 16, color = fg, weight = 600, align = "left") {
      c.font = weight + " " + size + "px Inter, Helvetica Neue, Arial, sans-serif";
      c.fillStyle = color;
      c.textAlign = align;
      c.textBaseline = "alphabetic";
      c.fillText(value, x, y);
      c.textAlign = "left";
    }
    function mono(x, y, value, size = 13, color = fg, align = "left") {
      c.font = "600 " + size + "px ui-monospace, Menlo, Consolas, monospace";
      c.fillStyle = color;
      c.textAlign = align;
      c.textBaseline = "alphabetic";
      c.fillText(value, x, y);
      c.textAlign = "left";
    }
    function cross(x, y, size = 4) {
      line(x - size, y, x + size, y, hair, 1);
      line(x, y - size, x, y + size, hair, 1);
    }
    function outline(x, y, w, h, col = hair) {
      line(x, y, x + w, y, col);
      line(x + w, y, x + w, y + h, col);
      line(x + w, y + h, x, y + h, col);
      line(x, y + h, x, y, col);
    }
    function dash(x, y, X, Y, col = hair) {
      c.save();
      c.setLineDash([4, 5]);
      line(x, y, X, Y, col, 1.2);
      c.restore();
    }
    function barcode(x, y, w, h, col) {
      let offset = 0;
      for (let i = 0; offset < w; i++) {
        const sw = [2, 1, 4, 2, 3, 1, 1, 5, 2, 1, 3][i % 11];
        rect(x + offset, y, Math.min(sw, w - offset), h, col);
        offset += sw + [2, 3, 1, 2, 4][i % 5];
      }
    }
    function signal(points, col = accent, start = 0.05) {
      path(points, null, hair, 1.4);
      const lens = points.slice(1).map((b, i) => Math.hypot(b[0] - points[i][0], b[1] - points[i][1]));
      const sum = lens.reduce((a, b) => a + b, 0);
      let reach = cap((track - start) / (1 - start)) * sum;
      for (let i = 0; i < lens.length; i++) {
        const a = points[i],
          b = points[i + 1],
          p = Math.min(1, reach / lens[i]);
        if (p <= 0) break;
        const x = a[0] + (b[0] - a[0]) * p,
          y = a[1] + (b[1] - a[1]) * p;
        line(a[0], a[1], x, y, col, 3);
        if (p < 1 || i === lens.length - 1) circ(x, y, 4.3, col);
        reach -= lens[i];
      }
    }
    function lattice(fade = 0.26) {
      c.save();
      c.globalAlpha = fade;
      for (let x = 24; x < 550; x += 27) for (let y = 25; y < 408; y += 27) circ(x, y, 1.05, hair);
      c.restore();
      [
        [16, 18],
        [544, 18],
        [16, 412],
        [544, 412],
      ].forEach(([x, y]) => cross(x, y, 4));
    }
    function tag(x, y, word, col = accent) {
      const width = 10 + word.length * 8.6;
      rect(x, y - 17, width, 24, col, null, 3);
      mono(x + 5, y, word, 13, col === ink ? paper : ink);
    }
    function clipped(x, y, w, h, r, face, border) {
      const vertices = [
        [x + r, y],
        [x + w - r, y],
        [x + w, y + r],
        [x + w, y + h - r],
        [x + w - r, y + h],
        [x + r, y + h],
        [x, y + h - r],
        [x, y + r],
      ];
      path(vertices, face, border, 1.3, true);
    }
    function ticket(x, y, w, h, face = paper, edge = ink) {
      clipped(x, y, w, h, 10, face, edge);
      for (let j = 0; j < 8; j++) line(x + 14 + j * 6, y + h - 9, x + 17 + j * 6, y + h - 9, edge, 1);
    }
    function wireFan() {
      c.save();
      c.globalAlpha = 0.74;
      for (let k = 0; k < 16; k++) {
        const oy = 85 + k * 12.5;
        c.beginPath();
        c.moveTo(-4, oy + 45);
        c.bezierCurveTo(130, oy + 45, 136, oy - 28, 254, oy - 28);
        c.bezierCurveTo(424, oy - 28, 425, oy + 21, 573, oy + 21);
        c.strokeStyle = k === 4 || k === 11 ? accent : hair;
        c.lineWidth = k === 4 || k === 11 ? 1.9 : 1;
        c.stroke();
      }
      c.restore();
    }
    function coverStock(peel = 0) {
      c.save();
      c.translate(293 + peel * 260, 211 + sway - peel * 180);
      c.rotate(-0.19 + peel * 0.63);
      c.transform(1, 0, -0.08, 0.98 - peel * 0.34, 0, 0);
      for (let i = 16; i >= 1; i--) {
        clipped(-190 + i * 0.9, -105 + i * 2, 380, 210, 13, i % 3 === 0 ? "#68798a" : "#1e3045", "#89919e");
      }
      ticket(-190, -105, 380, 210, paper, ink);
      rect(-178, -93, 23, 183, orange);
      for (let k = 0; k < 26; k++) {
        line(-176, -86 + k * 6.6, -158, -83 + k * 6.6, ink, 1);
      }
      mono(-136, -66, "SYSCOIN  /  GENESIS", 13, ink);
      text(-136, -8, "SEND", 61, ink, 820);
      line(-136, 12, 163, 12, ink, 1.2);
      mono(-136, 39, "TX  0xa018…ef0b", 16, ink);
      barcode(45, 54, 116, 25, ink);
      mono(-136, 73, "18 NOV 2026", 13, grey);
      c.restore();
    }
    lattice();
    if (scene === 0) {
      wireFan();
      coverStock();
    } else if (scene === 1) {
      c.save();
      c.translate(280, 217 + (1 - appear) * 24);
      c.rotate(-0.055 * (1 - arrival));
      for (let i = 6; i >= 0; i--)
        ticket(-187 + i * 2, -141 + i * 3, 374, 278, i % 2 ? ink : "#d0d2c7", ink);
      ticket(-187, -141, 374, 278, paper, ink);
      rect(-186, -139, 10, 273, blue);
      mono(-159, -108, "GENESIS / TRANSACTION", 15, ink);
      barcode(68, -126, 84, 21, ink);
      line(-159, -90, 153, -90, grey);
      mono(-159, -64, "HASH", 12, grey);
      text(-160, -33, "0xa018…ef0b", 32, ink, 650);
      line(-159, -17, 153, -17, grey);
      mono(-159, 10, "GENESIS BLOCK", 12, grey);
      text(-162, 64, "10,968", 58, ink, 660);
      tag(64, 52, "SUCCESS", mint);
      line(-159, 79, 153, 79, grey);
      mono(-159, 110, "ETHEREUM-COMPATIBLE EXECUTION", 13, grey);
      c.restore();
      // The first advance pulls the printed cover away and physically uncovers its receipt.
      const peel = ease(time / 1.4);
      if (peel < 1) {
        c.save();
        c.globalAlpha = 1 - cap((peel - 0.54) / 0.46);
        coverStock(peel);
        c.restore();
      }
    } else if (scene === 2) {
      c.save();
      c.translate((1 - appear) * 35, 0);
      for (let i = 5; i >= 0; i--)
        clipped(68 + i * 7, 65 + i * 8, 389, 264, 16, i % 2 ? "#385767" : "#223e4c", "#6f9191");
      clipped(68, 65, 389, 264, 16, "#153847", "#8daaa2");
      mono(90, 97, "GENESIS EDGE BATCH", 15, mint);
      text(90, 149, "10,436", 54, paper, 650);
      for (let i = 0; i < 6; i++) {
        const y = 180 + i * 18;
        outline(92, y, 87, 11, "#64958e");
      }
      signal(
        [
          [179, 229],
          [199, 229],
          [199, 200],
          [226, 200],
        ],
        mint
      );
      c.save();
      c.translate((1 - arrival) * 41, 0);
      ticket(226, 170, 196, 112, paper, ink);
      mono(242, 193, "EDGE BLOCK", 13, grey);
      text(241, 234, "10,968", 39, ink, 700);
      barcode(244, 248, 145, 15, ink);
      c.restore();
      c.restore();
    } else if (scene === 3) {
      mono(33, 57, "EDGE BATCHER", 15, fg);
      c.save();
      c.translate(55, 103);
      for (let i = 4; i >= 0; i--) {
        const off = i * 5;
        ticket(off, off, 128, 164, i % 2 ? "#aecee1" : paper, ink);
      }
      for (let i = 0; i < 12; i++) {
        line(15, 18 + i * 10, 98 + Math.sin(i) * 10, 18 + i * 10, blue, i % 3 === 0 ? 3 : 1.5);
      }
      c.restore();
      signal(
        [
          [201, 183],
          [235, 183],
          [265, 128],
          [307, 128],
        ],
        orange
      );
      signal(
        [
          [201, 204],
          [239, 204],
          [275, 281],
          [308, 281],
        ],
        mint,
        0.16
      );
      clipped(308, 80, 218, 97, 8, paper, ink);
      text(323, 116, "Core", 29, ink, 700);
      mono(324, 144, "FULL BLOB BYTES", 14, ink);
      clipped(308, 234, 218, 96, 8, "#102a56", "#99b5fc");
      text(323, 270, "Gateway", 27, paper, 700);
      mono(324, 300, "ORDERED DIGESTS", 14, mint);
      for (let i = 0; i < 7; i++) {
        rect(81 + i * 14, 318, 9, 9, i % 2 ? mint : paper);
      }
      mono(58, 357, "PUBLICATION ROUTES", 13, fg);
    } else if (scene === 4) {
      const s = options.size;
      clipped(38, 63, 477, 286, 11, "#e4e3d5", ink);
      rect(39, 64, 476, 43, ink);
      mono(56, 91, "APPLICATION PAYLOAD", 13, paper);
      mono(492, 91, s.name, 19, paper, "right");
      mono(57, 141, "CORE BLOBS", 14, grey);
      mono(295, 141, "EDGE COMMIT IDs", 14, grey);
      line(267, 122, 267, 276, grey);
      text(53, 204, String(s.blobs), 67, ink, 700);
      text(290, 204, s.ids.toLocaleString("en-US"), 60, blue, 700);
      mono(295, 232, "BYTES", 13, grey);
      for (let k = 0; k < s.blobs; k++) {
        const x = 57 + (k % 16) * 11.7,
          y = 224 + Math.floor(k / 16) * 13;
        rect(x, y, 8, 9, k < Math.ceil(appear * s.blobs) ? blue : "#aab5b5");
      }
      line(57, 266, 496, 266, grey);
      text(57, 307, "Gateway relay", 23, ink, 580);
      text(494, 308, s.relay.toLocaleString("en-US") + " B", 28, ink, 700, "right");
      mono(39, 376, "INCLUDES BATCH CONTEXT", 13, grey);
    } else if (scene === 5) {
      const cx = 147,
        cy = 214;
      for (let i = 37; i >= 0; i--) {
        c.save();
        c.translate(cx, cy + i * 0.83);
        c.scale(1, 0.56);
        c.rotate(-0.31);
        circ(0, 0, 75, i % 4 === 0 ? "#5e7286" : "#20374d", i % 6 === 0 ? "#91a0aa" : "#40546b");
        c.restore();
      }
      c.save();
      c.translate(cx, cy);
      c.scale(1, 0.56);
      c.rotate(-0.31);
      circ(0, 0, 74, "#d2c7a5", "#f0e1ba", 2);
      for (let r = 21; r <= 64; r += 8) circ(0, 0, r, null, "#657382", 1.2);
      c.restore();
      text(cx, cy + 7, "H", 32, ink, 800, "center");
      mono(59, 307, "PARENT HEADER", 14, fg);
      signal(
        [
          [218, 211],
          [258, 211],
          [290, 117],
          [328, 117],
        ],
        orange
      );
      dash(219, 238, 264, 238, fg);
      dash(264, 238, 295, 299, fg);
      dash(295, 299, 324, 299, fg);
      rect(329, 84, 197, 76, "#263d54", "#92a1ae", 5);
      mono(343, 108, "SYSCOIN CORE", 13, orange);
      text(343, 140, "Work target", 23, paper, 650);
      rect(329, 262, 197, 76, "#1a2e46", "#798b9c", 5);
      mono(343, 286, "BITCOIN NODE", 13, paper);
      text(343, 316, "Active chain?", 21, paper, 620);
    } else if (scene === 6) {
      const centers = [
        [56, 211],
        [143, 211],
        [229, 211],
        [324, 149],
        [427, 149],
      ];
      signal(centers, accent, 0.04);
      dash(229, 211, 325, 277, hair);
      dash(325, 277, 426, 277, hair);
      [325, 426].forEach((x) => {
        outline(x - 16, 263, 32, 28, hair);
      });
      for (const [x, y] of centers.slice(0, 4)) {
        clipped(x - 18, y - 16, 36, 32, 5, x === 324 ? "#b17d50" : "#f4e5c8", "#60482e");
      }
      for (let i = 0; i < 10; i++) {
        const a = (i * Math.PI) / 5 - Math.PI / 2,
          x = 427 + Math.cos(a) * 62,
          y = 149 + Math.sin(a) * 62;
        circ(x, y, 4.3, i < Math.floor(10 * arrival) ? accent : hair);
        line(427 + Math.cos(a) * 46, 149 + Math.sin(a) * 46, x, y, hair);
      }
      circ(427, 149, 43, "#43503b", "#eff1cb", 2);
      text(427, 155, "LOCK", 20, paper, 750, "center");
      mono(323, 62, "SENTRY QUORUM", 15, ink);
      mono(291, 337, "COMPETING BRANCH", 13, grey);
      mono(24, 257, "CORE BLOCKS", 13, ink);
    } else if (scene === 7) {
      c.save();
      c.translate(0, (1 - appear) * 18);
      ticket(38, 60, 327, 140, "#c9e3d7", ink);
      mono(58, 88, "GENESIS  /  EDGE BATCH", 14, ink);
      text(56, 147, "10,436", 55, ink, 690);
      barcode(242, 121, 91, 31, ink);
      c.restore();
      signal(
        [
          [177, 201],
          [177, 232],
          [216, 232],
          [216, 263],
        ],
        mint
      );
      c.save();
      c.translate((1 - arrival) * 28, 0);
      clipped(178, 243, 346, 123, 11, paper, ink);
      mono(198, 274, "GATEWAY  /  EXECUTION EVENT", 14, ink);
      text(196, 326, "31,362", 49, ink, 690);
      mono(373, 319, "BLOCK", 13, grey);
      c.restore();
      mono(32, 397, "MATCH THE BATCH COMMITMENT", 13, fg);
    } else if (scene === 8) {
      mono(29, 64, "GATEWAY BATCH  9,448", 16, fg);
      for (let i = 0; i < 3; i++) {
        const x = 27 + i * 173;
        rect(x, 83, 153, 61, i === 2 ? paper : "#24447f", i === 2 ? ink : "#93a9d5", 4);
        text(x + 76, 122, (31360 + i).toLocaleString("en-US"), 27, i === 2 ? ink : paper, 650, "center");
      }
      signal(
        [
          [452, 144],
          [452, 179],
          [279, 179],
          [279, 213],
        ],
        orange
      );
      c.save();
      c.translate(0, (1 - arrival) * 14);
      clipped(56, 209, 447, 141, 10, paper, ink);
      mono(75, 239, "NEVM / TANENBAUM SETTLEMENT", 15, ink);
      text(75, 281, "Batch 9,448", 39, ink, 650);
      line(75, 294, 480, 294, grey);
      mono(75, 325, "PROOF MODE", 14, grey);
      rect(251, 302, 228, 32, orange, null, 3);
      mono(365, 323, "V8 TESTNET MOCK", 17, ink, "center");
      c.restore();
    } else if (scene === 9) {
      c.save();
      c.translate(59, 96);
      for (let j = 3; j >= 0; j--) {
        clipped(j * 5, j * 10, 159, 138, 9, j % 2 ? "#a7b2a2" : "#c1c7b7", ink);
      }
      clipped(0, 0, 159, 138, 9, "#233d49", ink);
      mono(13, 29, "ARCHIVE", 15, paper);
      for (let i = 0; i < 5; i++) {
        rect(14, 46 + i * 15, 130, 8, i % 2 ? "#8a9d96" : "#718981", null, 1);
        circ(126, 50 + i * 15, 2.6, options.archive ? mint : orange);
      }
      c.restore();
      if (options.archive)
        signal(
          [
            [233, 180],
            [283, 180],
            [306, 213],
            [340, 213],
          ],
          blue
        );
      else {
        dash(235, 181, 279, 181, grey);
        line(288, 179, 305, 200, "#aa422f", 3);
        line(306, 179, 288, 200, "#aa422f", 3);
        dash(310, 211, 341, 211, grey);
      }
      ticket(342, 156, 158, 123, paper, ink);
      mono(357, 181, "READER", 14, ink);
      text(356, 222, options.archive ? "Hash" : "Find", 27, ink, 650);
      text(356, 251, options.archive ? "matches" : "a copy", 25, ink, 650);
      line(61, 330, 498, 330, grey);
      mono(
        61,
        354,
        options.archive ? "RETAINED BYTES AVAILABLE" : "NO PAYLOAD FROM THIS ARCHIVE",
        14,
        grey
      );
    } else if (scene === 10) {
      const a = [275, 111],
        b = [125, 224],
        d = [279, 224],
        e = [440, 224];
      mono(57, 47, "REGTEST / HASH-BASED FINALITY", 14, mint);
      circ(a[0], a[1], 43, "#183843", "#a3d1c2", 2);
      text(a[0], a[1] + 7, "ID", 27, paper, 750, "center");
      mono(338, 116, "SLH-DSA", 16, paper);
      [b, d, e].forEach((p, i) => {
        signal(
          [
            [a[0], a[1] + 45],
            [a[0], 174],
            [p[0], 174],
            [p[0], p[1] - 22],
          ],
          i === 1 ? mint : hair,
          i * 0.08
        );
        circ(p[0], p[1], 21, i === 1 ? mint : "#244451", hair);
        mono(p[0], p[1] + 5, String(i + 1), 15, i === 1 ? ink : paper, "center");
      });
      signal(
        [
          [279, 246],
          [279, 288],
        ],
        mint,
        0.14
      );
      rect(172, 289, 214, 61, paper, null, 4);
      mono(279, 315, "WOTS+ VOTE", 17, ink, "center");
      mono(279, 335, "ASSIGNED SLOT", 12, grey, "center");
      mono(57, 392, "PUBLIC ACTIVATION UNSET", 14, mint);
    } else {
      wireFan();
      const records = [
        ["GENESIS", "10,968", "EDGE BLOCK"],
        ["GATEWAY", "31,362", "EXECUTION BLOCK"],
        ["TANENBAUM NEVM", "9,448", "GATEWAY BATCH"],
      ];
      records.forEach(([name, id, kind], i) => {
        const x = 42 + i * 31 + (1 - appear) * i * 15,
          y = 51 + i * 107;
        c.save();
        c.translate(x, y);
        c.rotate((i - 1) * 0.035);
        clipped(0, 0, 403, 104, 10, i === 2 ? mint : i === 1 ? "#d6e0dd" : paper, ink);
        rect(13, 13, 7, 76, i === 0 ? blue : i === 1 ? "#2a746c" : "#c36644");
        mono(32, 31, name, 15, ink);
        text(30, 78, id, 41, ink, 680);
        mono(189, 73, kind, 13, grey);
        barcode(326, 22, 52, 59, ink);
        c.restore();
      });
    }
  }
  window.drawStackAtlas = art;
})();
