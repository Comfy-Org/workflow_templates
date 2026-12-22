#!/usr/bin/env node
// Render a ComfyUI compositor stack locally. See references/thumbnails.md.
const fs = require("node:fs");
const path = require("node:path");
const { parseArgs } = require("node:util");
const { spawn, execFileSync } = require("node:child_process");
const { once } = require("node:events");
const { pipeline } = require("node:stream/promises");
const { createCanvas, loadImage } = require("@napi-rs/canvas");

function autoGrid(count) {
  const cols = Math.ceil(Math.sqrt(count)),
    rows = Math.ceil(count / cols);
  const w = 1000 / cols,
    h = 820 / rows;
  return Array.from({ length: count }, (_, i) => {
    const row = Math.floor(i / cols),
      n = Math.min(cols, count - row * cols);
    return [540 + ((i % cols) - (n - 1) / 2) * w, 130 + (row + 0.5) * h, w - 10, h - 10];
  });
}

function validate(data, imgs, slots) {
  if (data.length < 2 || imgs.length !== data.length || slots.length !== data.length)
    throw Error("Expected one PNG and grid slot per layer, including the background");
  data.forEach((b, i) => {
    if (
      ![b.x, b.y, b.width, b.height].every(Number.isFinite) ||
      b.width !== imgs[i].width ||
      b.height !== imgs[i].height
    )
      throw Error("Check dimensions and PNG order at layer " + i);
    if (
      b.rotation ||
      b.flipH ||
      b.flipV ||
      b.visible === false ||
      (b.opacity ?? 1) !== 1 ||
      (b.blend ?? "normal") !== "normal"
    )
      throw Error("Use the unedited compositor output at layer " + i);
    const slot = slots[i];
    if (!Array.isArray(slot) || slot.length !== 4 || !slot.every(Number.isFinite))
      throw Error("Invalid slot " + i);
    const [x, y, w, h] = slot;
    if (
      w <= 18 ||
      h <= 18 ||
      x - w / 2 < 0 ||
      x + w / 2 > 1080 ||
      y - h / 2 < 100 ||
      y + h / 2 > 980
    )
      throw Error("Slot outside the grid area at layer " + i);
  });
  if (data[0].x !== 0 || data[0].y !== 0) throw Error("Expected a full background at (0, 0)");
}

function makeRenderer(source, imgs, data, slots, title, dark) {
  const N = data.length,
    { width, height } = data[0];
  const baseScale = Math.min(1000 / width, 820 / height);
  const mix = (a, b, t) => a + (b - a) * t,
    ease = (t) => {
      t = Math.max(0, Math.min(1, t));
      return t * t * t * (10 + t * (-15 + 6 * t));
    };
  const c = createCanvas(1080, 1080),
    g = c.getContext("2d");
  const box = (x, y, w, l, r) => {
    g.beginPath();
    g.roundRect(x - w / 2, y - l / 2, w, l, r);
  };
  function render(t) {
    const bg = g.createLinearGradient(300, 0, 690, 1080);
    bg.addColorStop(0, "#fbf7eb");
    bg.addColorStop(0.52, "#f6f5ed");
    bg.addColorStop(1, "#a2dfd6");
    g.fillStyle = bg;
    g.fillRect(0, 0, 1080, 1080);
    const turn = ease((t - 0.75) / 1.44) * (1 - ease((t - 2.2) / 1.46));
    const close = ease((t - 4.82) / 1.34);
    const grid = ease((t - 2.16) / 1.48) * (1 - close);
    const ang = turn * 1.05,
      scale = (1 - 0.22 * turn) * baseScale;
    const W = width * scale,
      H = height * scale;
    // Limit the projected bounds during the turn, especially on wide inputs.
    const spread = Math.min(675 * turn, 1040 - W * Math.cos(ang));
    const shear = Math.min(0.24 * turn, (860 - H - 95 * turn) / W);
    g.fillStyle = "#103834";
    g.textAlign = "center";
    g.font = "bold 39px Arial";
    g.fillText(title, 540, 76, 960);
    g.font = "500 38px Georgia";
    g.fillText("One image. " + N + " layers.", 540, 1021);
    for (let i = 0; i < N; i++) {
      const b = data[i],
        im = imgs[i],
        z = (N <= 5 ? i / (N - 1) : i < 3 ? i * 0.135 : 0.27 + (0.73 * (i - 2)) / (N - 3)) - 0.5;
      const [gx, gy, gw, gh] = slots[i];
      const u = grid;
      const x = mix(540 + z * spread, gx, u),
        y = mix(540 - z * turn * 95, gy, u);
      const a = Math.cos(ang),
        d = -shear;
      const fit = Math.min((gw - 18) / b.width, (gh - 18) / b.height);
      const iw = mix(b.width * scale, fit * b.width, u),
        ih = mix(b.height * scale, fit * b.height, u);
      const ix = (b.x + b.width / 2 - width / 2) * scale * (1 - u),
        iy = (b.y + b.height / 2 - height / 2) * scale * (1 - u);
      const bw = mix(W, gw, u),
        bh = mix(H, gh, u);
      g.save();
      g.translate(x, y);
      g.transform(a, d, 0, 1, 0, 0);
      box(0, 0, bw, bh, 18);
      g.fillStyle =
        (dark.has(i) ? "rgba(6,58,59," : "rgba(255,255,255,") +
        (dark.has(i) ? ease((u - 0.8) / 0.2) : 0.42 * ease((u - 0.8) / 0.2)) +
        ")";
      g.fill();
      g.strokeStyle = "rgba(20,65,60," + (0.29 * turn + 0.22 * u) + ")";
      g.lineWidth = 1.8;
      g.stroke();
      g.clip();
      if (dark.has(i)) {
        g.shadowColor = "rgba(0,45,43," + 0.85 * turn + ")";
        g.shadowBlur = 12;
      }
      g.drawImage(im, ix - iw / 2, iy - ih / 2, iw, ih);
      g.restore();
    }
    const orig = Math.max(1 - ease((t - 0.68) / 0.24), ease((t - 6.14) / 0.24));
    if (orig > 0) {
      g.save();
      g.globalAlpha = orig;
      box(540, 540, W, H, 18);
      g.clip();
      g.drawImage(source, 540 - W / 2, 540 - H / 2, W, H);
      g.restore();
    }
  }
  return (t) => {
    render(t);
    return c;
  };
}

async function encode(render, prefix, dir) {
  const fps = 60,
    frames = 408,
    step = 5;
  const cover = createCanvas(480, 480),
    ctx = cover.getContext("2d");
  const args = ["-loop", "0", "-lossy", "-q", "66", "-m", "4"];
  const ms = (k) => Math.round((k * 1000) / fps);
  async function* video() {
    for (let k = 0; k < frames; k++) {
      const canvas = render(k / fps);
      if (k % step === 0) {
        ctx.drawImage(canvas, 0, 0, 480, 480);
        const file = path.join(dir, k + ".png");
        fs.writeFileSync(file, cover.toBuffer("image/png"));
        args.push("-d", String(ms(Math.min(k + step, frames)) - ms(k)), file);
      }
      yield Buffer.from(canvas.data());
    }
  }
  const mp4 = path.join(dir, "review.mp4"),
    webp = path.join(dir, "cover.webp");
  const ff = spawn(
    "ffmpeg",
    [
      "-loglevel",
      "error",
      "-f",
      "rawvideo",
      "-pix_fmt",
      "rgba",
      "-s",
      "1080x1080",
      "-r",
      String(fps),
      "-i",
      "pipe:0",
      "-c:v",
      "libx264",
      "-crf",
      "16",
      "-pix_fmt",
      "yuv420p",
      "-movflags",
      "+faststart",
      mp4,
    ],
    { stdio: ["pipe", "ignore", "inherit"] },
  );
  const [[code]] = await Promise.all([once(ff, "close"), pipeline(video(), ff.stdin)]);
  if (code !== 0) throw Error("FFmpeg failed with code " + code);
  execFileSync("img2webp", [...args, "-o", webp]);
  fs.renameSync(mp4, prefix + ".mp4");
  fs.renameSync(webp, prefix + "-1.webp");
}

async function main() {
  const { values: o } = parseArgs({
    options: {
      source: { type: "string" },
      layers: { type: "string" },
      layout: { type: "string" },
      prefix: { type: "string" },
      title: { type: "string", default: "Layer separation" },
      grid: { type: "string" },
      preview: { type: "boolean" },
      help: { type: "boolean" },
    },
  });
  const usage =
    "render_layer_cover.cjs --source poster.png --layers png_dir --layout layout.json --prefix output/name [--title text] [--grid grid.json] [--preview]";
  if (o.help) return console.log(usage);
  if (!o.source || !o.layers || !o.layout || !o.prefix) throw Error(usage);
  const read = (f) => JSON.parse(fs.readFileSync(f, "utf8"));
  const layout = read(o.layout),
    grid = o.grid ? read(o.grid) : {};
  const files = fs
    .readdirSync(o.layers)
    .filter((f) => /\.png$/i.test(f))
    .sort((a, b) => a.localeCompare(b, "en", { numeric: true }));
  // Check the entire export before writing even the first preview. File identity
  // also covers symlinks, hard links and case-insensitive filesystems.
  const previews = { source: 0, stack: 2.18, grid: 4, return: 5.55 };
  const suffixes = o.preview ? Object.keys(previews).map((key) => "-" + key + ".png") : [".mp4", "-1.webp"];
  const inputs = [o.source, o.layout, o.grid, ...files.map((f) => path.join(o.layers, f))]
    .filter(Boolean)
    .map((f) => fs.statSync(f, { bigint: true }));
  for (const suffix of suffixes) {
    const output = o.prefix + suffix;
    const stat = fs.statSync(output, { bigint: true, throwIfNoEntry: false });
    if (stat && inputs.some((input) => input.dev === stat.dev && input.ino === stat.ino))
      throw Error("Output would overwrite an input: " + output);
  }
  const imgs = await Promise.all(
    files.map((f) => loadImage(fs.readFileSync(path.join(o.layers, f)))),
  );
  const data = Array.isArray(layout)
    ? layout
    : layout.offsets?.map(([x, y], i) => ({
        x,
        y,
        width: imgs[i]?.width,
        height: imgs[i]?.height,
      }));
  if (!data) throw Error("Expected compositor_bboxes or an offsets array");
  const slots = grid.slots ?? autoGrid(data.length);
  validate(data, imgs, slots);
  if (layout.canvas && (layout.canvas[0] !== data[0].width || layout.canvas[1] !== data[0].height))
    throw Error("Canvas dimensions do not match the background");
  const source = await loadImage(fs.readFileSync(o.source));
  if (Math.abs(source.width / source.height / (data[0].width / data[0].height) - 1) > 0.02)
    throw Error("Source and background aspect ratios differ");
  if (grid.dark?.some((i) => !Number.isInteger(i) || i < 0 || i >= data.length))
    throw Error("Invalid dark slot index");
  const render = makeRenderer(source, imgs, data, slots, o.title, new Set(grid.dark));
  const parent = path.dirname(o.prefix);
  fs.mkdirSync(parent, { recursive: true });
  if (o.preview) {
    for (const [name, t] of Object.entries(previews))
      fs.writeFileSync(o.prefix + "-" + name + ".png", render(t).toBuffer("image/png"));
    return;
  }
  const dir = fs.mkdtempSync(path.join(parent, ".layer-cover-"));
  try {
    await encode(render, o.prefix, dir);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}
if (require.main === module)
  main().catch((e) => {
    console.error(e.message);
    process.exitCode = 1;
  });
module.exports = { autoGrid, validate, makeRenderer };
