/* Original two-tone print portraits for fictional Studio characters.
   Field names and palette order are part of each returning character's design. */
(() => {
  "use strict";
  const ns = "http://www.w3.org/2000/svg";
  const ink = "#232332", paper = "#fff0ce", brass = "#ffce69";
  // Background, paper disc, jacket, jacket shadow.
  const palettes = [
    ["#82cbbf", "#c1e5c4", "#d65a45", "#89344a"],
    ["#edb77a", "#f9d99a", "#247e79", "#194a54"],
    ["#bbaddc", "#e3d4ef", "#4b5698", "#343662"],
    ["#ee9782", "#ffc696", "#374874", "#253350"],
    ["#93bed9", "#c5dfe0", "#d68a36", "#9c4740"],
    ["#a7c490", "#d7de9b", "#2c5558", "#17333b"],
    ["#efbc90", "#ffddab", "#995471", "#5d3451"],
    ["#709aac", "#a9d1cf", "#438669", "#215152"],
  ];
  const complexions = [
    ["#ffd1a1", "#e49870", "#bf5e50"], ["#e8a176", "#bd654c", "#994439"],
    ["#a35d46", "#7c3c36", "#602c34"], ["#c47950", "#9a4836", "#7d3633"],
    ["#f4b586", "#d67b5e", "#a84a40"], ["#884d3b", "#643335", "#47232c"],
    ["#f1bd8b", "#c37a55", "#9f4d3b"],
  ];
  const inks = [
    ["#262535", "#4e5065"], ["#482833", "#854038"], ["#19303b", "#3c5e67"],
    ["#b34d32", "#ec8551"], ["#39304c", "#68537b"], ["#c6853b", "#ffce77"],
    ["#474154", "#999197"], ["#3b2731", "#704330"], ["#272939", "#425274"],
  ];

  // Each cut has an optional silhouette behind the neck, a foreground
  // fringe, and a second ink pass following the direction of the hair.
  const cuts = [
    [null,
      "M44 67Q30 47 44 29L37 30Q49 12 69 15C84 9 110 7 125 23L116 22Q119 37 104 45Q87 39 69 45L57 52L53 71Z",
      "M44 39Q64 7 112 21Q81 17 61 34L74 31Q55 38 48 51ZM74 36Q93 22 113 27Q99 27 87 34Z"],
    ["M46 85C27 66 34 43 45 29C28 36 13 17 32 9C50 1 65 9 63 23Q85 15 104 32L93 102L52 107Z",
      "M42 63C30 26 68 12 91 19Q118 26 115 55Q106 39 100 36Q85 49 60 49L51 71L48 64Z",
      "M44 53Q42 24 86 24Q62 27 52 42Q71 29 88 29Q59 38 44 53ZM29 19Q36 7 55 15Q40 13 29 19Z"],
    ["M37 101Q16 100 22 83C7 72 15 53 23 49Q18 33 35 30Q35 14 55 16Q65 3 81 12Q99 3 110 20Q128 18 127 34Q143 44 129 62C144 84 122 103 114 102Q102 111 80 102Z",
      "M33 60C24 41 40 19 69 18Q113 7 124 41Q119 54 107 45Q101 52 92 45Q81 52 73 45Q66 54 57 51L52 70L46 63Z",
      "M28 55Q23 39 40 37Q38 22 59 22Q69 10 84 21Q69 18 65 28Q50 24 48 38Q36 39 28 55ZM81 35Q87 20 103 29Q91 28 87 38Z"],
    [null,
      "M44 67Q32 49 47 31C59 14 94 13 108 30Q116 38 115 50L105 40Q93 43 78 41L62 39L54 51L52 69Z",
      "M44 55Q45 26 81 24L69 29L84 27Q59 34 55 43L58 33Z"],
    ["M49 31Q34 38 34 62L32 111Q45 126 64 116L97 114Q117 117 125 108L122 56Q119 30 96 26Z",
      "M39 63Q29 18 79 16Q121 12 121 58L107 45L101 37L101 47L81 47L76 38L76 48L57 49L53 71L47 64Z",
      "M41 56Q37 22 79 21Q60 24 56 41L55 33ZM68 39Q69 25 85 22Q77 26 75 37ZM91 22Q108 25 110 41Z"],
    ["M36 122C8 100 35 82 29 61Q27 32 54 23L96 29Q122 29 120 68C114 92 144 100 124 127Z",
      "M38 67C23 40 45 9 77 20C110 5 132 40 116 64Q110 37 80 34Q74 50 53 58L51 74L45 62Z",
      "M36 52Q38 19 72 26Q51 27 45 47L62 36ZM83 26Q104 15 115 43Q106 30 83 26ZM32 110Q38 104 35 92Q48 106 32 110Z"],
    [null,
      "M43 67C29 44 39 32 46 31Q42 16 59 20Q74 1 92 14Q108 9 110 21Q135 29 115 48Q104 49 96 42Q96 53 81 52Q73 42 60 44L52 70Z",
      "M44 50Q37 37 55 34Q49 23 67 25Q79 9 97 22Q80 17 75 31Q59 26 62 37Q50 37 44 50ZM94 29Q113 21 117 37Q107 29 94 29Z"],
    ["M65 28C18 17 22 48 19 64Q14 80 4 77Q19 96 34 69L44 50L55 92L82 105Z",
      "M43 65Q32 41 53 22Q80 4 103 28Q121 32 114 55Q109 44 105 41Q95 34 81 32Q75 48 54 54L52 71Z",
      "M46 50Q44 26 81 20Q59 28 54 41L73 30L58 45ZM22 65Q20 41 35 35Q24 49 22 65Z"],
    [null,
      "M45 67Q31 42 54 28Q59 11 87 15Q82 17 82 21Q103 7 123 19L114 26L125 27Q111 50 85 41Q66 36 59 47L52 70Z",
      "M43 51Q44 32 64 29Q70 18 78 20L68 30Q94 18 109 21Q87 27 80 35Q59 32 49 44Z"],
    ["M40 109Q28 90 36 64Q24 39 50 26L89 16Q125 19 120 71L130 106L109 113L97 100Z",
      "M39 64Q28 40 51 23Q69 9 91 20Q116 18 120 55Q99 49 88 31C85 47 65 47 61 60Q53 59 52 72Z",
      "M37 51Q35 32 59 24Q48 32 50 42Q56 22 83 24Q58 31 52 53ZM95 24Q112 24 114 44Z"],
    ["M52 26C14 39 40 64 21 79Q26 83 35 81C22 95 45 113 61 102L92 99L102 38Z",
      "M36 58C24 42 42 11 75 17Q99 6 115 24Q129 39 111 52Q113 37 97 35Q92 47 79 46L83 38Q77 46 61 49L52 70L47 63Z",
      "M34 54Q31 31 63 23Q51 30 50 36Q68 18 97 20Q66 25 58 40L56 34Q45 40 34 54ZM89 25Q123 12 118 42Q115 24 89 25Z"],
    [null,
      "M42 66C29 56 32 38 43 29L37 28Q47 18 60 19Q86 2 103 19C132 14 137 47 115 49L101 37Q88 50 70 42Q61 43 55 53L52 70Z",
      "M40 53Q39 29 69 25L57 33Q81 15 100 23Q82 22 74 33L69 31Q45 39 40 53ZM102 26Q122 16 125 37L118 30L118 35Z"],
    [null,
      "M43 68Q36 59 37 44Q31 35 40 32Q34 18 49 19Q56 8 68 13Q76 6 88 13Q102 8 110 20Q129 23 118 38Q116 46 104 42Q91 46 74 40L57 42L51 68Z",
      "M40 41Q44 34 43 29Q55 23 55 20Q68 25 78 16Q83 22 95 19Q87 28 72 25Q64 32 51 30ZM84 33Q96 29 103 23Q103 36 84 33Z"],
  ];

  // Use only the opaque member ID. No assignment depends on a display name,
  // profile, team, location, insertion order, clock or browser random state.
  function pick(id, field, count) {
    const text = String(id) + "/" + field;
    let h = 2166136261;
    for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
    h = Math.imul(h ^ h >>> 16, 0x7feb352d);
    h = Math.imul(h ^ h >>> 15, 0x846ca68b);
    return ((h ^ h >>> 16) >>> 0) % count;
  }

  function create(id, size = 96) {
    const n = (field, count) => pick(id, field, count);
    const [bg, halo, coat, fold] = palettes[n("print", palettes.length)];
    const [skin, shade, shadow] = complexions[n("face", complexions.length)];
    const [hair, shine] = inks[n("ink", inks.length)];
    const cut = n("silhouette", cuts.length), [back, fringe, streak] = cuts[cut];
    const beard = [0, 3, 6, 8, 12].includes(cut) ? n("jaw", 4) : 0;
    const style = n("coat", 6), angle = n("angle", 11) - 5;
    const width = [0.94, 1, 1.06][n("width", 3)];
    const head = "translate(82 95) rotate(" + angle + ") scale(" + width + " 1) translate(-82 -95)";
    const side = n("turn", 2) ? "translate(160 0) scale(-1 1)" : "";
    if (!Number.isFinite(size) || size <= 0) size = 96;
    let layer;
    function add(tag, attrs) {
      const el = document.createElementNS(ns, tag);
      for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
      if (layer) layer.append(el);
      return el;
    }
    const svg = add("svg", {xmlns:ns, class:"studio-portrait", width:size, height:size,
      viewBox:"0 0 160 160", "aria-hidden":"true", focusable:"false"});
    function group(parent, transform = "") {
      layer = parent;
      return layer = add("g", {transform, stroke:"none", "stroke-linejoin":"round", "stroke-linecap":"round"});
    }
    function path(d, fill, stroke = "none", weight = 1.7) {
      add("path", {d, fill, stroke, "stroke-width":weight});
    }
    function line(d, color = ink, weight = 1.7) { path(d, "none", color, weight); }
    function oval(cx, cy, rx, ry, fill) { add("ellipse", {cx, cy, rx, ry, fill}); }

    const figure = group(svg, side);
    path("M0 0H160V160H0Z", bg);
    oval(96, 78, 68, 68, halo);
    line(["M-5 117L37 75M-5 125L34 86M-5 133L32 96",
      "M128 25L151 2M135 27L155 7M141 30L160 11",
      "M19 49Q29 8 84 3M11 49Q18 16 47 5"][n("edition", 3)], paper, 1.2);
    if (back) { group(figure, head); path(back, hair, ink); }
    layer = figure;
    // Shoulders, neck and collar.
    path("M7 166Q9 141 28 132L60 118L96 115L132 130Q151 138 157 166Z", coat, ink, 2.4);
    path("M9 163Q16 143 29 138L40 134L36 139L59 129L79 162ZM129 136Q140 145 142 164H129L124 143L133 151Z", fold);
    path("M60 90L96 95L96 116L109 124Q97 156 51 125L59 118Z", skin, ink, 2);
    path("M61 96L95 101V116L99 119L76 130L59 120Z", shade);
    path("M61 91L95 101V111Q80 117 61 107Z", shadow);
    if (style === 0 || style === 1) {
      path("M48 117Q68 143 109 120L104 113Q73 121 54 108Z", style ? fold : coat, ink);
      path("M54 117Q69 131 105 119L107 125Q72 144 50 124Z", style ? coat : fold, ink);
      if (style) line("M40 141Q83 153 129 136M39 149Q81 162 132 144", paper, 3);
      else line("M53 125L43 135L51 147M108 125L117 135L110 147", fold, 3);
    } else if (style === 2 || style === 3) {
      path("M53 117Q81 146 104 120L110 160H66Z", style === 2 ? paper : fold, ink);
      path("M56 109L76 163H49L36 143L45 136L35 134ZM99 112L94 163H120L124 146L114 138L122 136Z", coat, ink, 2);
      line("M51 139L68 162M111 139L100 163", fold, 3);
      if (style === 3) oval(89, 144, 2, 2, brass);
    } else if (style === 4) {
      path("M48 118L55 111L83 134L98 113L109 120L109 145L85 136L59 146Z", paper, ink, 2);
      line("M85 136L87 162");
      oval(93, 150, 2, 2, paper);
    } else {
      path("M45 124Q43 112 56 109Q73 116 99 111Q110 112 111 123L102 138L70 144L47 134Z", fold, ink, 2);
      path("M46 119Q70 136 109 119Q101 141 61 138L48 132Z", coat, ink);
      line("M56 129Q77 137 100 128", paper);
    }
    line("M30 151L33 164M137 150L134 163");

    // The entire head, including spectacles and hair, shares one pose.
    const face = group(figure, head);
    const chin = ["Q110 101 94 111Q87 115 65 101", "Q106 110 87 108Q73 107 65 101",
      "L107 105Q101 112 84 110L65 101"][n("chin", 3)];
    path("M44 68C37 31 65 22 87 24Q116 24 115 58L116 71L112 90" + chin +
      "Q57 97 51 86Q38 88 36 73Q35 58 44 68Z", skin, ink, 2.3);
    path("M44 69Q41 43 64 35L103 32L112 48Q82 45 70 50Q55 63 58 75L65 84L65 92Q75 104 84 107Q71 104 54 87L51 81Q39 85 38 72Q38 64 44 69Z", shade);
    add("path", {d:"M96 49L110 49L111 53L104 51ZM98 74L112 70L108 79Z", fill:paper, opacity:.25});
    path("M44 72Q45 67 52 75L50 80L46 79Z", shadow);
    line("M40 70Q46 65 51 76M51 81L53 85", ink, 1.5);
    if (beard === 1 || beard === 2) {
      path("M51 66L57 71Q59 94 78 96L91 102L103 95L112 82L112 91" + chin + "Q58 98 53 86Z", hair, ink);
      path("M56 79Q63 101 89 107Q67 105 57 89Z", shine);
    }
    if (!beard && n("stud", 3) !== 0) {
      if (n("hoop", 2)) line("M45 84C36 98 56 98 49 83", brass, 3.4);
      oval(47, 84, 2.8, 2.8, brass);
    }
    path(fringe, hair, ink, 2);
    path(streak, shine);
    if (cut === 3 || cut === 12) line("M41 50L44 47M46 50L49 47M42 55L45 52M46 56L49 53M44 61L47 58", shine, 2);

    const glance = n("gaze", 3) - 1, upper = n("lid", 4) + 4;
    const brow = ["M-12 -7Q-5 -17 8 -10L10 -7Q-4 -10 -12 -5Z",
      "M-11 -8L-6 -12L9 -10L9 -7L-6 -9Z", "M-11 -6Q-5 -12 8 -11L9 -9Q-2 -10 -11 -6Z"][n("brow", 3)];
    for (const far of [false, true]) {
      group(face, far ? "translate(102 65) scale(-.84 .95)" : "translate(71 66)");
      path(brow, ink);
      path("M-8 0Q-1 -" + upper + " 7 0Q1 6 -8 0Z", paper);
      const x = (far ? -1 : 1) * glance;
      oval(x, 0, 3.6, upper / 2 + .55, ink);
      oval(x + 1, -1, 1.05, 1.05, paper);
      line("M-10 -1L-8 0Q-1 -" + upper + " 7 0", ink, 1.9);
      line("M-6 5Q-3 6 0 6", shade, 1.3);
    }
    layer = face;
    path("M85 65L91 71L96 80L88 84L82 81Z", shade);
    line(["M88 66Q89 72 95 79L91 81M83 81L86 82", "M90 73Q99 80 91 81M83 81L86 82",
      "M89 68L93 80L89 82M83 81L85 82"][n("nose", 3)], ink, 1.5);
    if (n("freckles", 3) === 1) {
      for (const [x, y] of [[62,78],[68,76],[73,80],[79,77],[104,76],[108,79],[110,74]]) oval(x,y,1,1,shadow);
    }
    const smile = n("smile", 4);
    if (smile === 1 && !beard) {
      path("M77 89Q87 93 101 88Q91 105 77 89Z", paper, ink, 1.5);
    } else {
      path("M78 90Q87 88 90 89L101 89Q91 101 78 90Z", shadow);
      line(["M77 89Q87 94 101 88","M78 89Q89 94 101 89","M77 91Q92 92 100 88","M78 88Q83 93 99 90"][smile]);
    }
    if (beard >= 2) path("M72 94Q77 83 89 85Q101 82 105 92Q95 91 89 88Q81 93 72 94Z", hair, ink, 1.3);
    const glasses = n("specs", 8);
    if (glasses < 3) {
      const frame = glasses === 0 ? "#662c32" : ink;
      line("M47 65L57 64M84 64Q87 62 91 64M114 62L116 61", frame, 2.4);
      line(glasses === 1 ?
        "M57 60Q69 57 84 60Q84 78 71 77Q56 78 57 60ZM91 60Q104 56 114 59Q115 76 103 76Q91 77 91 60Z" :
        "M84 65a13 12 0 1 1-26 0a13 12 0 1 1 26 0ZM114 64a11.5 11.5 0 1 1-23 0a11.5 11.5 0 1 1 23 0Z",
        frame, 2.2);
      line("M61 63L64 60M94 62L96 60", paper, 1.4);
    }
    return svg;
  }
  window.StudioPortrait = {create};
})();
