import timeline from "./timeline.json";
export const { marks: m, frames, cues, rate } = timeline;
type Context = CanvasRenderingContext2D;
type Images = Record<string, CanvasImageSource>;
const white = "#fbf4dc",
  black = "#101616",
  orange = "#fd5129",
  lime = "#cafa62",
  cyan = "#68ebff",
  gold = "#ffbf46";
const PI = Math.PI,
  TAU = PI * 2,
  cos = Math.cos,
  sin = Math.sin;
const clamp = (x: number) => Math.max(0, Math.min(1, x));
const ease = (v: number) => 1 - (1 - clamp(v)) ** 3;
const smooth = (v: number) => clamp(v) ** 2 * (3 - 2 * clamp(v));
const rnd = (i: number) => {
  const a = sin(i * 2351.972 + 35) * 7457.7;
  return a - Math.floor(a);
};
const pad = (n: number) => String(n).padStart(2, "0");
const wallStart = m.wall - 0.06,
  tvEnd = 18.628; // Keep the three opening shots on the original cut.
const change = [
  0,
  m.boxes - 0.06,
  m.party - 0.06,
  m.numbers - 0.06,
  wallStart,
  m.question - 0.06,
  13.19,
  m.stamp,
  m.later,
];
const channels = [
  "rocket",
  "boxes",
  "party",
  "numbers",
  "wall",
  "face",
  "what",
  "wall",
  "wall",
];
const addrs = ["Cheerios", "Kellogg’s", "Kodak", "Crest"];
const lengths: Record<string, number> = {
  rocket: 155,
  boxes: 78,
  party: 54,
  numbers: 69,
  face: 78,
  what: 59,
  w01: 101,
  w03: 101,
  w06: 101,
  w07: 101,
  w08: 101,
  w10: 101,
  citrus: 210,
  slice: 210,
  offer: 210,
};
const cuts = ["citrus", "offer", "slice"],
  names = ["Citrus Rush", "Offer First", "Slice First"];
const current = (t: number) =>
  Math.max(0, change.filter((v) => v <= t).length - 1);
const frameAt = (id: string, s: number) =>
  "frames/" +
  id +
  "/" +
  (Math.max(0, Math.floor(s * 30)) % (lengths[id] || 102)) +
  ".jpg";
// Keep the evidence replay at 30 source frames per real second.
const testFrame = (t: number) =>
  Math.floor(clamp((t - m.orangeStart) / (2 * rate)) * 60);
const layerKeys = [
  m.cutoff,
  m.quote,
  m.templates,
  m.frames,
  m.cents,
  m.ledger,
  m.checker,
];
const level = (t: number) =>
  Math.max(0, layerKeys.filter((v) => t >= v - 0.1).length - 1);
export function sources(seconds: number) {
  const t = seconds * rate;
  const a: Record<string, string> = {};
  if (t < tvEnd) {
    const ch = current(t),
      id = channels[ch],
      u = t - change[ch];
    if (id === "wall") {
      for (let i = 0; i < 12; i++)
        a[i] = frameAt("w" + pad(i + 1), t - wallStart + 0.07 * i);
    } else a.main = frameAt(id, u);
    if (u < 0.1 || t > tvEnd - 0.1)
      a.noise = "noise/" + (Math.floor(t * 60) % 6) + ".png";
  } else if (t < m.catch - 0.08) {
    for (const id of cuts) a[id] = frameAt(id, t - tvEnd);
    if (t >= m.cheap - 0.1) a.slice = "slice/001.jpg";
  } else if (t < m.agent - 0.2) {
    a.ui = "ui/situation.png";
    a.slice = "slice/001.jpg";
  } else if (t < m.slice - 0.1) {
    a.ui = "ui/home.png";
    for (const id of cuts) a[id] = frameAt(id, t - m.agent);
  } else if (t < m.plan - 0.08) {
    a.slice = "slice/" + String(testFrame(t) + 1).padStart(3, "0") + ".jpg";
    for (let i = 0; i < 7; i++)
      a[i] = "slice/" + String(i * 10 + 1).padStart(3, "0") + ".jpg";
  } else if (t < m.upload - 0.08) {
    a.ui = "ui/verdict.png";
  } else if (t < m.cost - 0.05 || t >= m.end - 0.12) {
    a.ice = "glacier.png";
    if (t < m.tip + 0.32) a.clip = frameAt("citrus", t - m.upload + 0.1);
    if (t >= m.frames - 0.15 && t < m.cents)
      for (let i = 0; i < 4; i++)
        a[i] = "slice/" + String(i * 20 + 1).padStart(3, "0") + ".jpg";
  } else if (t >= m.yours - 0.2) {
    a.ui = "ui/review.png";
    a.card = frameAt("party", Math.min(1.6, t - m.yours + 0.21));
  }
  return a;
}
export function paint(c: Context, seconds: number, images: Images) {
  // Screen choreography follows the edit clock. Captions use the audio clock.
  const t = seconds * rate;
  const fill = (
    color: string | CanvasGradient,
    x = 0,
    y = 0,
    w = 1920,
    h = 940,
    r = 0,
  ) => {
    c.fillStyle = color;
    if (r) {
      c.beginPath();
      c.roundRect(x, y, w, h, r);
      c.fill();
    } else c.fillRect(x, y, w, h);
  };
  function grad(
    x: number,
    y: number,
    u: number,
    v: number,
    ...colors: string[]
  ) {
    const g = c.createLinearGradient(x, y, u, v);
    colors.forEach((a, i) => g.addColorStop(i / (colors.length - 1), a));
    return g;
  }
  function radial(x: number, y: number, r: number, ...colors: string[]) {
    const g = c.createRadialGradient(x, y, 0, x, y, r);
    colors.forEach((a, i) => g.addColorStop(i / (colors.length - 1), a));
    return g;
  }
  function line(
    x: number,
    y: number,
    u: number,
    v: number,
    color: string,
    width = 2,
  ) {
    c.strokeStyle = color;
    c.lineWidth = width;
    c.beginPath();
    c.moveTo(x, y);
    c.lineTo(u, v);
    c.stroke();
  }
  function circ(
    x: number,
    y: number,
    r: number,
    color: string | CanvasGradient,
    stroke = 0,
  ) {
    c.beginPath();
    c.arc(x, y, r, 0, TAU);
    if (stroke) {
      c.lineWidth = stroke;
      c.strokeStyle = color;
      c.stroke();
    } else {
      c.fillStyle = color;
      c.fill();
    }
  }
  function txt(
    s: string,
    x: number,
    y: number,
    size: number,
    col = white,
    font = "bold Arial",
    align: CanvasTextAlign = "left",
    max = 1900,
  ) {
    c.font = font.replace(" ", " " + size + "px ");
    c.textAlign = align;
    c.textBaseline = "alphabetic";
    c.fillStyle = col;
    c.fillText(s, x, y, max);
  }
  function mono(
    s: string,
    x: number,
    y: number,
    col = white,
    n = 29,
    align: CanvasTextAlign = "left",
  ) {
    txt(s, x, y, n, col, "bold Consolas", align);
  }
  function move(
    x: number,
    y: number,
    scale: number,
    angle: number,
    paintIt: () => void,
  ) {
    c.save();
    c.translate(x, y);
    c.rotate(angle);
    c.scale(scale, scale);
    paintIt();
    c.restore();
  }
  function clip(
    x: number,
    y: number,
    w: number,
    h: number,
    r: number,
    fn: () => void,
  ) {
    c.save();
    c.beginPath();
    c.roundRect(x, y, w, h, r);
    c.clip();
    fn();
    c.restore();
  }
  function photo(
    key: string,
    x: number,
    y: number,
    w: number,
    h: number,
    r = 0,
  ) {
    const img = images[key];
    if (!img) return;
    const dr = () => c.drawImage(img, x, y, w, h);
    if (r) clip(x, y, w, h, r, dr);
    else dr();
  }
  function ui(
    sx: number,
    sy: number,
    sw: number,
    sh: number,
    x: number,
    y: number,
    w: number,
    h: number,
  ) {
    if (images.ui) c.drawImage(images.ui, sx, sy, sw, sh, x, y, w, h);
  }
  function logo(x: number, y: number, k: number, color = white) {
    move(x, y, k, 0, () => {
      c.fillStyle = lime;
      for (const pts of [
        [
          [0, 0],
          [53, -96],
          [74, -96],
          [22, 0],
        ],
        [
          [36, 0],
          [78, -76],
          [117, 0],
          [95, 0],
          [77, -35],
          [58, 0],
        ],
      ]) {
        c.beginPath();
        for (const [u, v] of pts) c.lineTo(u, v);
        c.closePath();
        c.fill();
      }
      txt("AdPilot", 127, 0, 123, color);
    });
  }
  const tag = (s: string, x: number, y: number, col = lime) => {
    circ(x + 7, y - 10, 7, col);
    mono(s, x + 30, y, col, 28);
  };
  const enter = (start: number, d = 0.42) => ease((t - start) / d);
  function stamp(s: string, x: number, y: number, at: number, w: number) {
    if (t < at) return;
    const p = enter(at, 0.16);
    move(x, y, 1 + 0.6 * (1 - p) - 0.035 * sin(p * PI), -0.104, () => {
      fill("#ffefc9", -w / 2, -106, w, 212, 8);
      c.lineWidth = 9;
      c.strokeStyle = "#b62713";
      c.strokeRect(-w / 2 + 15, -91, w - 30, 182);
      txt(s, 0, 55, 148, "#c12b15", "normal Impact", "center", w - 85);
      for (let i = 0; i < 290; i++)
        fill(
          "#fff1cf99",
          (rnd(i) - 0.5) * (w - 35),
          (rnd(i + 500) - 0.5) * 175,
          2 + 6 * rnd(i + 99),
          2,
        );
    });
  }
  function pointer(x: number, y: number, click: number) {
    if (click > 0 && click < 0.36)
      circ(x, y, 10 + 88 * ease(click / 0.36), "#ceff79", 4);
    move(x, y, 1 - 0.16 * sin(PI * clamp(click / 0.22)), -0.2, () => {
      c.beginPath();
      c.moveTo(0, 0);
      c.lineTo(8, 62);
      c.lineTo(21, 46);
      c.lineTo(35, 73);
      c.lineTo(48, 66);
      c.lineTo(34, 39);
      c.lineTo(56, 37);
      c.closePath();
      c.strokeStyle = "#101315";
      c.lineWidth = 7;
      c.stroke();
      c.fillStyle = "#fff";
      c.fill();
    });
  }
  function scan(x: number, y: number, w: number, h: number) {
    fill(
      radial(
        x + w * 0.47,
        y + h * 0.47,
        w * 0.63,
        "#f9dda411",
        "#35221703",
        "#120b06a8",
      ),
      x,
      y,
      w,
      h,
    );
    for (let j = 0; j < h; j += 5) fill("#0b090a30", x, y + j, w, 1.7);
    fill("#ffffdf09", x, y + ((t * 123) % h), w, 12);
  }
  function chrome(x: number, y: number, r: number) {
    circ(x + 4, y + 9, r + 3, "#190e0a");
    circ(
      x,
      y,
      r,
      grad(
        x - r,
        y - r,
        x + r,
        y + r,
        "#524134",
        "#fffdcc",
        "#baa879",
        "#5e4a32",
        "#cdb890",
      ),
    );
    circ(
      x,
      y,
      r - 6,
      grad(x - r, y - r, x + r, y + r, "#0b0909", "#493633", "#191612"),
    );
    for (let i = 0; i < 52; i++) {
      const a = (i * TAU) / 52;
      line(
        x + (r - 17) * cos(a),
        y + (r - 17) * sin(a),
        x + (r - 6) * cos(a),
        y + (r - 6) * sin(a),
        "#f2d8ac69",
        2,
      );
    }
    move(
      x,
      y,
      1,
      0.47 + current(t) * 1.12 - 0.74 * (1 - enter(change[current(t)], 0.17)),
      () => {
        fill("#150f0d", -15, -r + 11, 30, 2 * r - 20, 6);
        fill("#f7e0b0", -8, -r + 11, 13, 2 * r - 28, 5);
        fill("#f14d23", -6, -r + 10, 10, 14, 3);
      },
    );
  }
  function vintage() {
    const ch = current(t);
    if (t < wallStart) {
      fill(grad(0, 0, 1820, 700, "#a0210d", "#e74b21", "#fd7445"));
      // A printed atomic starburst behind the set.
      move(1210, 470, 1, t * 0.035, () => {
        c.fillStyle = "#ffb26125";
        for (let i = 0; i < 34; i++) {
          c.rotate(TAU / 34);
          c.beginPath();
          c.moveTo(0, 0);
          c.lineTo(1790, -51);
          c.lineTo(1790, 51);
          c.fill();
        }
      });
      line(84, 122, 532, 122, white, 3);
      mono("THE AD ARCHIVE", 86, 99, white, 34);
      txt("1960", 62, 404, 230, white, "normal Impact", "left", 490);
      mono("ON THE AIR", 131, 482, white, 33);
      circ(99, 471, 12, "#fff59a");
      txt(
        addrs[ch],
        83,
        684 + 42 * (1 - enter(change[ch], 0.42)),
        84,
        "#fff4da",
        "italic Georgia",
        "left",
        467,
      );
      line(84, 745, 530, 745, "#fee8be", 3);
      mono("CH. " + pad(ch + 1) + "   /   U.S. TV", 84, 803, white, 32);
      move(
        1240,
        477,
        0.943 + 0.038 * enter(0, 1) + (0.027 * t) / 9,
        0.004 * sin(t),
        () => {
          for (const x of [-490, 490])
            fill("#382116", x - 32, 392, 64, 108, 12);
          fill("#551b0c77", -594, -386, 1240, 844, 68);
          fill("#261814", -625, -423, 1250, 846, 65);
          fill(
            grad(0, -419, 0, 414, "#d58443", "#66331d", "#90471d", "#4a2013"),
            -619,
            -416,
            1238,
            828,
            60,
          );
          for (let j = 0; j < 151; j++)
            fill(
              j % 2 ? "#1b0a0727" : "#ffcc861d",
              -604,
              -388 + j * 5.13,
              1208,
              1 + rnd(j) * 3,
            );
          fill("#d8b77f", -589, -386, 1178, 772, 42);
          fill(
            grad(0, -378, 0, 378, "#0e1110", "#422f22", "#0e0a07"),
            -583,
            -380,
            1166,
            760,
            38,
          );
          fill(
            grad(-544, -325, 200, 375, "#69594b", "#cfbea1", "#705b45"),
            -551,
            -352,
            925,
            704,
            90,
          );
          fill("#161414", -539, -341, 901, 682, 101);
          clip(-525, -327, 873, 654, 106, () => {
            photo("main", -525, -327, 873, 654);
            if (images.noise) photo("noise", -525, -327, 873, 654);
            scan(-525, -327, 873, 654);
            fill(
              grad(-483, -277, -292, 42, "#ffffff4e", "#ffffff00"),
              -526,
              -328,
              872,
              653,
            );
          });
          line(398, -354, 398, 353, "#cfb183", 2);
          txt("Vision", 485, -293, 34, "#ffe8b4", "italic Georgia", "center");
          chrome(486, -180, 69);
          chrome(486, -16, 51);
          circ(486, 82, 10, "#ff5820");
          circ(483, 79, 4, "#ffedce");
          for (let j = 0; j < 23; j++) {
            fill("#96775a", 425, 131 + j * 9, 121, 5, 2);
            fill("#090906", 425, 130 + j * 9, 121, 4, 2);
          }
        },
      );
    } else {
      fill("#160e09");
      const focus = channels[ch] !== "wall";
      const zoom =
        1.02 +
        0.045 * (t - wallStart) +
        2.8 * smooth((t - m.later - 1.93) / 1.04);
      move(960, 470, zoom, -0.014, () => {
        for (let i = 0; i < 12; i++) {
          const x = ((i % 4) - 2) * 480 + 6,
            y = (Math.floor(i / 4) - 1.5) * 334 + 5;
          fill(
            grad(x, y, x + 200, y + 300, "#9e6737", "#583922", "#d49f63"),
            x,
            y,
            468,
            324,
            26,
          );
          fill("#170e08", x + 10, y + 9, 448, 306, 24);
          photo(String(i), x + 19, y + 17, 429, 289, 42);
        }
      });
      if (focus) {
        fill("#090d0d99");
        move(960, 470, 0.96 + 0.09 * enter(change[ch], 1.45), -0.028, () => {
          fill("#ffdc90", -571, -422, 1142, 844, 41);
          fill(black, -562, -413, 1124, 826, 37);
          photo("main", -536, -396, 1072, 792, 60);
        });
      }
      if (images.noise) photo("noise", 0, 0, 1920, 940);
      scan(0, 0, 1920, 940);
      if (ch === 7) {
        fill("#100f0bb3");
        stamp("DID IT WORK?", 960, 470, m.stamp, 1270);
      }
      if (ch === 8) {
        fill("#100f0bbf");
        const p = smooth((t - m.later) / 1.14);
        txt(
          "" + Math.round(1960 + p * 66),
          960,
          660,
          495,
          white,
          "normal Impact",
          "center",
        );
        fill(orange, 525, 740, 870 * p, 10);
      }
    }
  }

  function caseStudy() {
    fill(black);
    if (t < m.catch - 0.08) {
      const p = enter(m.cheap - 0.12, 0.49),
        q = enter(m.four - 0.1, 0.32);
      const start = t - tvEnd;
      fill("#fcf0d4");
      mono("SOLA    /    WHICH AD GETS THE BUDGET?", 84, 99, black, 31);
      mono("SIMULATED CAMPAIGN", 1836, 99, black, 27, "right");
      line(84, 134, 1836, 134, black, 3);
      if (p < 1) {
        move(-p * 1500, 0, 1, 0, () => {
          txt("$1,500", 75, 393, 235, black, "normal Impact");
          txt("left to spend", 799, 384, 83, black, "italic Georgia");
        });
      }
      const y = 459 - 270 * p;
      for (let i = 0; i < 3; i++) {
        const j = cuts[i],
          x = 83 + i * 593;
        const up = (1 - ease((start - 0.11 * i) / 0.74)) * 590;
        if (i === 2) {
          const left = x + (80 - x) * p,
            h = 312 + 299 * p;
          photo(j, left, y + up, 565 + 526 * p, h, 8);
          txt(names[i], left, y + h + up + 67, 46, black);
          mono("03", left + 558 + p * 530, y + h + up + 61, black, 32, "right");
        } else {
          const slide = p * 1960;
          photo(j, x - slide, y + up, 565, 312, 8);
          txt(names[i], x - slide, y + 379 + up, 46, black);
          mono(pad(i + 1), x + 558 - slide, y + 373 + up, black, 32, "right");
        }
      }
      if (p > 0)
        move(1281 + (1 - p) * 690, 0, 1, 0, () => {
          mono("DELHI  /  LOWEST COST", 0, 244, black, 34);
          txt("$4", -17, 545 + 30 * (1 - q), 317, "#dd3b12", "normal Impact");
          txt("per order", 2, 635, 77, black, "italic Georgia");
          if (t >= m.fund - 0.04) {
            fill(black, 0, 698, 555, 101, 8);
            txt("Fund this ad?", 36, 766, 49, white);
            if (t >= m.countdown) {
              const v = Math.floor((t - m.countdown) / 0.51);
              circ(487, 749, 39, lime);
              txt(
                String(Math.max(1, 3 - v)),
                487,
                770,
                58,
                black,
                "bold Arial",
                "center",
              );
            }
          }
        });
    } else if (t < m.agent - 0.2) {
      if (t < m.rules - 0.15) {
        tag("THE RESULTS REPORT", 86, 105);
        txt("What’s missing?", 78, 266, 128);
        const start = enter(m.catch - 0.09, 0.6);
        fill("#f6f1de", 82, 354, 1756, 457, 8);
        for (let i = 0; i < 3; i++) {
          const x = 148 + i * 570;
          mono(
            ["VERSION", "COST PER ORDER", "RETURN RATE"][i],
            x,
            454,
            black,
            32,
          );
          txt(
            ["Slice First", "$4.00", "4%"][i],
            x,
            624 + (1 - start) * 45,
            93,
            black,
          );
        }
        line(142, 497, 1761, 497, black);
        fill("#ed4b21", 143, 691, 1548 * enter(m.catch + 0.66, 0.76), 9);
      } else {
        const q = enter(m.rules - 0.17, 0.42);
        photo("slice", 902 + 110 * (1 - q), 0, 1672, 940);
        fill(grad(750, 0, 1095, 0, "#101616", "#10161600"), 749, 0, 370, 940);
        tag("FROM THE CLIENT’S BRIEF", 85, 102);
        const asks = ["Can visible", "Returns", "Late reports"];
        const needs = ["in the first second", "at most 8%", "excluded"];
        [m.rules, m.returns, m.late].forEach((s, i) => {
          const k = enter(s - 0.09, 0.37);
          if (k <= 0) return;
          const y = 246 + i * 228;
          line(86, y - 82, 814, y - 82, "#63716a");
          move(84 + 100 * (1 - k), y, 1, 0, () => {
            txt(asks[i], 0, 0, 70, white);
            txt(needs[i], 0, 79, 66, lime, "italic Georgia");
          });
        });
      }
    } else if (t < m.slice - 0.1) {
      const a = enter(m.agent - 0.22, 0.41);
      const z = enter(m.reads - 0.18, 0.56);
      if (z < 1) {
        move(960, 465 - 650 * z, 1.4 * a, 0, () => logo(-270, 52, 1));
      }
      if (z > 0)
        move(0, 950 * (1 - z), 1, 0, () => {
          // Close-up of the deployed home view, followed by each moving cut.
          const travel = smooth((t - m.reads) / 2.6);
          ui(205, 179 + 16 * travel, 1490, 337, 15, 30, 1890, 427);
          for (let i = 0; i < 3; i++) {
            const x = 71 + 601 * i;
            photo(cuts[i], x, 496, 572, 322, 16);
            txt(names[i], x, 881, 41);
          }
          pointer(410 + 1220 * travel, 708 + 35 * travel, t - 43.52);
        });
    } else if (t < m.plan - 0.08) {
      const elapsed = testFrame(t) / 30;
      const late = elapsed >= 2;
      fill("#151918");
      tag("SLICE FIRST    /    DELHI", 76, 88);
      mono(
        "FRAME " + pad(testFrame(t)) + "   /   30 FPS",
        1844,
        88,
        white,
        30,
        "right",
      );
      photo("slice", 76, 136, 1038, 584, 8);
      const col = late ? "#ff8155" : white;
      mono("TIME IN THE AD", 1180, 209, white, 29);
      txt(
        elapsed.toFixed(2) + "s",
        1163,
        398,
        172,
        col,
        "normal Impact",
        "left",
        653,
      );
      line(1175, 456, 1837, 456, "#607067");
      txt(late ? "Can appears" : "No can yet", 1174, 555, 73, col);
      txt("Deadline   1.00s", 1177, 639, 48, "#bfc6bd");
      for (let i = 0; i < 7; i++)
        photo(String(i), 76 + i * 252, 777, 244, 132, 3);
      fill("#0a0e12b5", 76, 777, 1756, 132);
      fill("#a6fa5e55", 76, 777, 878, 132);
      line(954, 754, 954, 919, lime, 5);
      const play = 77 + elapsed * 874;
      line(play, 746, play, 925, "#fff", 6);
      circ(play, 749, 10, white);
      stamp("REFUSED", 581, 453, m.refuse, 781);
    } else {
      const p = enter(m.plan - 0.1, 0.47);
      fill("#191b1c");
      const shift = enter(m.plan + 3.6, 0.7);
      move(0, 110 * (1 - p), 1, 0, () => {
        ui(22, 156, 2310, 275, 11, 40, 1898, 226);
        const s = 1.15 - 0.34 * shift;
        ui(24, 421, 1152, 563, 35, 270, 1152 * s, 563 * s);
        if (shift > 0) {
          ui(1187, 421, 1138, 444, 1950 - 960 * shift, 270, 902, 352);
          fill("#212827", 83, 789, 1743, 103, 7);
          txt("Next test", 119, 858, 45, lime);
          txt("Change the opening headline on Offer First.", 444, 858, 44);
          txt("$220", 1760, 858, 51, lime, "bold Arial", "right");
        } else {
          fill("#242a27", 1480, 328, 348, 481, 14);
          mono("HELD BACK", 1524, 415, white, 31);
          txt("$250", 1518, 559, 115, lime, "normal Impact");
          txt("All eligible", 1524, 653, 44);
          txt("caps met.", 1524, 713, 44);
        }
      });
    }
  }

  function sea() {
    const end = t >= m.end - 0.12;
    const n = level(t);
    const dive = smooth((t - 63.14) / 1.73);
    const back = end ? 1 : smooth((t - 92.23) / 1.31);
    const depth = clamp((t - 64) / 28);
    const surface = end
      ? 260
      : 638 - (1019 + depth * 1470) * dive * (1 - back) - 400 * back;
    const dry = t < 64.45 && !end;
    const w = end
      ? 730
      : 1370 + 1040 * dive - (1370 + 1040 * dive - 711) * back;
    const x = end ? 1430 : 1374 + 308 * dive - (1374 + 308 * dive - 555) * back;
    const y = surface + sin(t * 1.57) * 4;
    fill(grad(0, 0, 0, 940, "#0a4760", "#041e38", "#021329"));
    if (y > 0) {
      fill(
        grad(0, 0, 0, y, "#80c8d9", "#ceeee6", "#ffda98"),
        0,
        0,
        1920,
        y + 4,
      );
      circ(x - 132, y - 122, Math.min(140, w * 0.16), "#fff3be");
      for (let i = 0; i < 23; i++) {
        const a = rnd(i) * 2300 - 470 + 14 * sin(t * 0.48 + i);
        const b = y - 38 - rnd(i + 34) * Math.min(y, 433);
        fill(
          "#fffde431",
          a,
          b,
          42 + rnd(i + 99) * 264,
          rnd(i + 222) * 12 + 2,
          4,
        );
      }
      for (let i = 0; i < 5; i++) {
        const a = x - 305 - i * 74,
          b = y - 236 - (i % 3) * 22 + sin(t + i) * 8;
        line(a - 14, b - 7, a, b, "#172c39", 3);
        line(a, b, a + 12, b - 9, "#172c39", 3);
      }
    }
    const roof = Math.max(0, y);
    fill(
      grad(
        0,
        roof,
        0,
        940,
        dry || back > 0.7 ? "#13899b" : "#073f5a",
        "#062b47",
        "#04152a",
      ),
      0,
      roof,
      1920,
      940 - roof,
    );
    // Rays, ice and particles are independently projected as the camera descends.
    for (let i = 0; i < 16; i++) {
      const u = 1900 * rnd(i + 87) + 35 * sin(i + t * 0.28);
      c.beginPath();
      c.moveTo(u, roof);
      c.lineTo(u - 251, 940);
      c.lineTo(u - 369, 940);
      c.lineTo(u - 34, roof);
      c.fillStyle = grad(0, roof, 0, 968, "#78f4ff0e", "#71edff01");
      c.fill();
    }
    photo("ice", x - w / 2, y - w * 0.3, w, w * 1.2);
    if (y >= -8) {
      fill("#c8ffefac", 0, y - 2, 1920, 6);
      for (let i = 0; i < 94; i++) {
        const a = 2020 * rnd(i) - 192 + 23 * sin(t * 1.08 + i);
        const b = y + rnd(i + 21) * 57 - 4 + 2 * sin(i + t * 1.75);
        fill(
          i % 3 ? "#defcef80" : "#03afbd7a",
          a,
          b,
          18 + rnd(i + 22) * 120,
          1.1 + 3 * rnd(i + 42),
          3,
        );
      }
    }
    for (let j = 0; j < 87; j++) {
      const a = 1920 * rnd(j + 52) + 10 * sin(j + t),
        b =
          1020 -
          ((rnd(j) * 1060 + t * (20 + 52 * rnd(j + 72)) + dive * 228) % 1060);
      if (b < roof + 15) continue;
      const r = 1 + 9 * rnd(j + 35) ** 5;
      circ(a, b, r, "#acffff50", r > 3 ? 1.3 : 0);
      if (r > 3) circ(a - r * 0.34, b - r * 0.4, r * 0.19, "#ecffff83");
    }
    if (end) {
      fill(grad(0, 0, 1225, 0, "#03182dfa", "#04172de4", "#061b3200"));
      logo(103, 350, 1.42);
      txt("Know what to fund.", 100, 500, 83, white, "bold Arial", "left", 897);
      txt("See why.", 102, 610, 100, lime, "italic Georgia");
      mono("github.com/Vaibhav0PS/AdPilot", 106, 756, white, 37);
      mono("AI AGENT HACKATHON 2026", 106, 867, cyan, 28);
      return;
    }
    if (t < 64.5) {
      move(-1065 * smooth((t - 63.35) / 0.86), 0, 1, 0, () => {
        mono("THE PART YOU SEE", 88, 100, black, 33);
        txt("Video to AI", 79, 250, 131, black, "bold Arial", "left", 751);
        const k = 1 - enter(m.tip - 0.05, 0.53);
        if (k > 0.01)
          move(1056 - 969 * k, 325 - 192 * (1 - k), k, 0, () => {
            fill(black, -8, -8, 450, 261, 15);
            photo("clip", 0, 0, 434, 245, 9);
            line(469, 121, 575, 121, black, 5);
            line(555, 105, 575, 121, black, 5);
            line(555, 137, 575, 121, black, 5);
            txt(t >= m.done ? "Done?" : "AI", 600, 152, 73, black);
          });
        if (k < 1) {
          txt("Only the tip.", 87, 404, 100, "#053551", "italic Georgia");
          line(686, 374, 1166, 374, black, 3);
          line(1166, 374, 1395, 264, black, 3);
          circ(1395, 264, 10, orange);
        }
        mono("AMAZON BEDROCK   /   NOVA 2 LITE", 92, 816, cyan, 34);
      });
    }
    const short = [
      "Report cutoff",
      "Rule verification",
      "Local templates",
      "Video frames",
      "Exact arithmetic",
      "Call budget & cache",
      "Independent checks",
    ];
    if (t >= 64.18 && back < 0.97) {
      fill(grad(415, 0, 1616, 0, "#03172ffa", "#04223cd9", "#03183100"));
      const a = enter(layerKeys[n] - 0.14, 0.36);
      move(-1140 * back - (1 - a) * 96, 0, 1, 0, () => {
        tag(
          "BELOW THE SURFACE    /    " + pad(n + 1) + " OF 07",
          89,
          100,
          cyan,
        );
        const titles = [
          "Was it on time?",
          "Show the source.",
          "Skip the call.",
          "What played?",
          "Count every cent.",
          "Check before calling.",
          "Check it again.",
        ];
        txt(titles[n], 79, 260, 111, white, "bold Arial", "left", 1150);
        const h = t - layerKeys[n];
        const details = [
          "AWS Lambda   /   streaming function URL",
          "Python   /   exact quotes from the brief",
          "Local extraction   /   911 distinct texts",
          "OpenCV   /   Nova 2 Lite on Amazon Bedrock",
          "Python   /   integer arithmetic",
          "DynamoDB   /   daily call counter",
          "Independent evaluator   /   Python & SQL",
        ];
        if (n === 0) {
          const p = enter(m.cutoff, 0.98);
          line(97, 535, 1120, 535, "#68c2dd", 3);
          line(661, 391, 661, 645, gold, 5);
          mono("CUTOFF", 603, 363, gold, 33);
          for (let i = 0; i < 5; i++) {
            const u = 121 + i * 218;
            if (p * 5 >= i) {
              circ(u, 535, 15, i < 3 ? lime : orange);
              mono(
                i < 3 ? "USE" : "LATE",
                u,
                603,
                i < 3 ? lime : "#ffaf8b",
                32,
                "center",
              );
            }
          }
          if (h > 1.45) txt("Discarded", 776, 466, 54, white);
        } else if (n === 1) {
          fill("#f9f3dd", 88, 351, 985, 310, 8);
          mono("CLIENT’S RULE", 137, 421, black, 29);
          fill("#b8f760", 129, 525, 624 * enter(m.quote + 1.04, 0.73), 76);
          txt(
            "“The Sola can must appear",
            139,
            506,
            60,
            black,
            "italic Georgia",
          );
          txt("in the first second.”", 139, 586, 61, black, "italic Georgia");
          if (h > 2.42) stamp("VERIFIED", 899, 628, m.quote + 2.42, 456);
        } else if (n === 2) {
          const p = enter(m.templates, 1.16);
          txt("" + Math.round(486 * p), 77, 536, 214, lime, "normal Impact");
          txt("of 911 texts", 489, 525, 68, white, "italic Georgia");
          fill("#235276", 92, 598, 972, 24);
          fill(lime, 92, 598, ((972 * 486) / 911) * p, 24);
          txt("No model call required", 94, 712, 52);
        } else if (n === 3) {
          for (let i = 0; i < 4; i++) {
            const x = 91 + i * 266;
            photo(String(i), x, 382, 250, 141, 4);
            mono(((i * 2) / 3).toFixed(2) + "s", x, 576, white, 31);
          }
          fill(lime, 89 + 1037 * clamp(h / 2.65), 347, 5, 298);
          txt("Decode first. Sample real frames.", 91, 722, 50);
        } else if (n === 4) {
          mono("BUDGET IN CENTS", 92, 398, cyan, 35);
          txt("150,000", 85, 560, 149, white, "normal Impact");
          const p = enter(m.cents + 0.28, 1.06);
          fill("#3b5970", 90, 610, 950, 47, 5);
          fill(lime, 90, 610, ((950 * 5) / 6) * p, 47, 5);
          mono("125,000 ALLOCATED", 94, 726, lime, 35);
          mono("25,000 HELD", 1030, 726, white, 35, "right");
        } else if (n === 5) {
          const q = enter(m.ledger + 1.8, 0.6);
          const stages = ["Check cost", "Reuse if cached", "Call if needed"];
          for (let i = 0; i < 3; i++) {
            line(114, 386 + i * 116, 114, 402 + i * 116, cyan, 4);
            if (i < 2)
              line(114, 411 + i * 116, 114, 491 + i * 116, "#53afcc", 4);
            circ(114, 397 + i * 116, 15, h > i * 0.8 ? lime : cyan);
            txt(stages[i], 169, 417 + i * 116, 58);
          }
          if (q > 0)
            txt("494 cache hits", 663, 531, 61, lime, "italic Georgia");
        } else {
          const p = enter(m.checker + 0.15, 1.63);
          txt("" + Math.round(500 * p), 83, 567, 232, lime, "normal Impact");
          txt("decisions", 514, 545, 81, white, "italic Georgia");
          for (let j = 0; j < 50; j++)
            fill(j < 50 * p ? cyan : "#14374b", 92 + j * 19, 641, 13, 40);
        }
        line(91, 792, 1112, 792, "#58a9c3");
        mono(details[n], 92, 857, cyan, 35);
        if (n === 0) mono("CloudFormation", 1400, 843, white, 36);
      });
      const bx = 1657 + back * 400,
        by = 497;
      const pulse = (t - layerKeys[n] + 0.11) % 1.7;
      if (pulse > 0) {
        c.save();
        c.globalAlpha = 1 - pulse / 1.7;
        circ(bx, by, 40 + 175 * pulse, "#80fff8", 3);
        c.restore();
      }
      circ(bx, by, 11, lime);
      circ(bx, by, 25, white, 2);
      for (let i = 0; i < 7; i++) {
        line(
          1830,
          253 + 80 * i,
          1870,
          253 + 80 * i,
          i <= n ? lime : white,
          i === n ? 8 : 2,
        );
      }
    }
    if (back > 0.94) {
      move(0, 126 * (1 - enter(93.32, 0.37)), 1, 0, () => {
        txt(
          "What runs beneath",
          952,
          141,
          86,
          black,
          "bold Arial",
          "left",
          891,
        );
        for (let i = 0; i < 7; i++) {
          const py = 312 + i * 87;
          const left = [823, 803, 780, 737, 706, 674, 600][i];
          line(left, py, 1015, py, "#c3edffbf", 2);
          circ(left, py, 6, lime);
          mono(pad(i + 1), 1036, py + 14, lime, 35);
          txt(short[i], 1123, py + 16, 47);
        }
      });
    }
  }

  function evidence() {
    const start = t - m.cost;
    const bigger = t >= m.bigger - 0.1,
      results = t >= m.zero - 0.07;
    const tab = t >= m.yours - 0.2;
    if (tab) {
      fill("#111413");
      const z = enter(m.yours + 1.42, 0.69);
      const k = enter(m.yours - 0.2, 0.51);
      const dx = -z * 650;
      move(dx, 0, 1, 0, () => {
        tag("VIDEO REVIEW   /   KODAK", 90, 87);
        ui(0, 0, 1694, 1353, 84, 141, 946, 756);
        if (z < 0.94)
          move(
            392 + 608 * (1 - k),
            323 - 182 * (1 - k),
            1 - 0.25 * k,
            0.1 * (1 - k),
            () => {
              fill(white, -10, -10, 483 * (1 - k) + 10, 8);
              if (k < 1) photo("card", 0, 0, 442, 325, 13);
            },
          );
        pointer(580 + (1 - k) * 680, 392 - 128 * (1 - k), t - m.yours - 0.54);
      });
      const x = 1106 - 618 * z;
      const sc = 0.95 + 0.26 * z;
      ui(1749, 420, 870, 583, x, 95, 815 * sc, 546 * sc);
      mono("12 stills sent on request", x + 22, 95 + 546 * sc + 69, lime, 33);
      if (z > 0.8) {
        fill("#111413", 1513, 0, 407, 940);
        mono("ON AWS", 1532, 279, lime, 42);
        mono("NOVA 2 LITE", 1532, 358, white, 35);
        mono("IN BROWSER", 1532, 559, lime, 35);
        mono("TensorFlow.js", 1532, 622, white, 32);
        mono("MobileNet V2", 1532, 676, white, 32);
        mono("JavaScript", 1532, 730, white, 32);
        mono("+ Vite", 1532, 784, white, 32);
      }
      return;
    }
    fill(black);
    if (!bigger) {
      const p = enter(m.ship + 0.09, 0.58);
      const a = enter(m.estimate - 0.05, 0.39);
      const f = enter(m.cash - 0.12, 0.46);
      const r = enter(m.per - 0.11, 0.44);
      fill(lime);
      // Receipt feeds upward. The model cost gets a separate line from the estimate.
      move(0, -(1 - a) * 35, 1, 0, () => {
        mono("ADPILOT    /    MODEL COST", 91, 118, black, 37);
        line(93, 159, 1113, 159, black, 4);
        if (a === 0) txt("Cost.", 68, 630, 344, black, "normal Impact");
        if (a > 0) {
          const amount =
            t < m.ship + 0.09
              ? "$16.25"
              : p < 1
                ? "$" + (16.25 - 15.35 * p).toFixed(2)
                : "$0.90";
          const label =
            p > 0 ? "ENGINE RUN   /   UPPER BOUND" : "INITIAL AWS ESTIMATE";
          mono(label, 95, 268, black, 36);
          const y = 607 + 96 * (1 - a) - 29 * sin(p * PI);
          txt(amount, 67, y, 336, black, "normal Impact", "left", 1034);
          if (p === 0)
            txt("Projected cost per run", 94, 739, 61, black, "italic Georgia");
          else txt("for 500 decisions", 94, 739, 71, black, "italic Georgia");
        }
      });
      const e = enter(m.cost - 0.05, 0.29);
      move(
        1255 + (1 - e) * 686,
        46 - 18 * r,
        0.98 - 0.105 * r,
        0.043 - 0.064 * r,
        () => {
          fill("#20252031", 17, 18, 591, 802);
          fill("#fffcdf", 0, 0, 591, 802);
          for (let i = 0; i < 28; i++) {
            circ(i * 21 + 11, 800, 9, lime);
          }
          mono("ADPILOT", 54, 106, black, 53);
          mono("COST LEDGER   /   USD", 55, 163, black, 30);
          for (let i = 0; i < 27; i++) fill(black, 54 + 18 * i, 189, 9, 3);
          mono("Design estimate", 54, 256, black, 33);
          txt("$16.25", 51, 363, 103, black, "normal Impact");
          if (p > 0) line(43, 338, 353, 305, "#e35125", 8);
          mono("Never charged", 57, 418, "#a52f11", 32);
          if (f > 0) {
            move(0, 90 * (1 - f), 1, 0, () => {
              mono("1,548 model calls", 55, 492, black, 30);
              mono("Rounded upper bound", 55, 546, black, 30);
              txt("$0.90", 50, 694, 144, black, "normal Impact");
            });
          }
          for (let i = 0; i < 96; i++)
            fill(black, 56 + i * 5, 738, 1 + Math.floor(rnd(i) * 4), 25);
          if (r > 0) {
            fill(black, 0, 824, 592, 129, 4);
            txt("$0.0018 each", 28, 911, 72, lime, "bold Arial", "left", 538);
          }
        },
      );
      if (start < 0.3) fill(black, 0, 0, 1920 * (1 - e), 940);
    } else if (!results) {
      tag("VISION BENCHMARK    /    42 SYNTHETIC SCENES", 88, 112);
      txt("Same result.", 78, 284, 133);
      const cost = enter(m.same + 1.62, 0.68);
      for (let i = 0; i < 2; i++) {
        const x = 91 + 886 * i;
        txt(i ? "Qwen3 VL 235B" : "Nova 2 Lite", x, 418, 63, i ? white : lime);
        const q = enter(m.bigger - 0.05 + 0.44 * i, 1.5);
        for (let j = 0; j < 42; j++)
          fill(
            j < q * 42 ? (i ? white : lime) : "#2b3b3e",
            x + (j % 14) * 36,
            471 + Math.floor(j / 14) * 42,
            29,
            34,
            2,
          );
        txt(Math.round(42 * q) + "/42", x + 530, 567, 82, i ? white : lime);
        fill(i ? orange : lime, x, 681, 129 * cost * (i ? 6 : 1), 35);
        if (cost > 0.05)
          mono(
            i ? "ABOUT 6× THE COST" : "1× COST",
            x,
            794,
            i ? "#ff9974" : lime,
            40,
          );
      }
    } else {
      tag("INDEPENDENT CHECKER    /    500 CASES", 89, 113);
      const p = enter(m.zero, 0.77);
      txt("0", 63, 681 + 179 * (1 - p), 653, lime, "normal Impact");
      txt("failures", 106, 810, 79, white, "italic Georgia");
      for (let i = 0; i < 3; i++) {
        const startY = 293 + i * 203,
          amount = [459, 36, 5][i];
        const u = enter(m.zero + 0.18 * i, 0.87);
        const color = [lime, cyan, gold][i];
        line(692, startY - 134, 1818, startY - 134, "#60746e");
        txt(
          String(Math.round(amount * u)),
          687,
          startY,
          131,
          color,
          "normal Impact",
        );
        txt(
          ["Passed", "Passed with warnings", "Need human review"][i],
          963,
          startY - 17,
          61,
          white,
          "bold Arial",
          "left",
          865,
        );
      }
      fill(gold, 965, 738, 583 * enter(m.human, 0.56), 7);
    }
    if (!bigger || results) {
      txt(
        "Measured on the 500-request run of this engine (HackerRank Orchestrate, December 2026)",
        91,
        906,
        27,
        results ? "#dae5e6" : black,
        "normal Arial",
        "left",
        1710,
      );
    }
  }
  c.save();
  c.beginPath();
  c.rect(0, 0, 1920, 940);
  c.clip();
  if (t < tvEnd) vintage();
  else if (t < m.upload - 0.08) caseStudy();
  else if (t < m.cost - 0.05 || t >= m.end - 0.12) sea();
  else evidence();
  c.restore();
  // Dedicated subtitle rail. A word always occupies its final width.
  fill("#080f14", 0, 940, 1920, 140);
  const cue = cues.find((a) => a.t <= seconds && seconds < a.end);
  if (cue) {
    c.font = "bold 53px Arial";
    const widths = cue.words.map((w) => c.measureText(w.label).width);
    const total = widths.reduce((a, b) => a + b, 0) + (widths.length - 1) * 15;
    const scale = Math.min(1, 1810 / total);
    let u = -total / 2;
    move(960, 1027, scale, 0, () => {
      cue.words.forEach((word, i) => {
        const highlight =
          /\$|^out\.$|90¢|cost|tip|8%|zero|500|1960|adpilot/i.test(word.label);
        const active =
          seconds >= word.t && (!cue.words[i + 1] || seconds < cue.words[i + 1].t);
        const bump = active ? sin(PI * clamp((seconds - word.t) / 0.18)) : 0;
        const col = active
          ? word.label === "out." && t >= m.refuse
            ? "#ff7852"
            : lime
          : seconds < word.t
            ? "#b8c2c9"
            : highlight
              ? "#d6ffc0"
              : "#fff";
        move(
          u + widths[i] / 2,
          -5 * bump,
          1 + bump * (highlight ? 0.065 : 0.026),
          0,
          () => {
            txt(word.label, 0, 0, 53, col, "bold Arial", "center");
          },
        );
        u += widths[i] + 15;
      });
    });
  }
  fill(
    t >= m.upload && t < m.cost ? cyan : lime,
    0,
    1075,
    1920 * clamp((seconds * 60) / frames),
    5,
  );
}
