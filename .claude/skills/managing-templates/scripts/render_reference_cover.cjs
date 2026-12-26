#!/usr/bin/env node
// Square multi-reference video cover. See references/reference-video-cover.md.
const fs = require("node:fs"),
  path = require("node:path");
const { parseArgs } = require("node:util");
const { spawn, execFileSync } = require("node:child_process");
const { once } = require("node:events");
const { pipeline } = require("node:stream/promises");
const { createCanvas, loadImage } = require("@napi-rs/canvas");

const FPS = 24,
  SIDE = 1080;
const mix = (a, b, t) => a + (b - a) * t;
const step = (a, b, x) => Math.min(1, Math.max(0, (x - a) / (b - a)));
const ease = (t) => t * t * (3 - 2 * t);
const smooth = (a, b, x) => ease(step(a, b, x));
function check(ok, msg) {
  if (!ok) throw Error(msg);
}
function range(n, lo, hi, name) {
  check(Number.isFinite(n) && n >= lo && n <= hi, name + " must be between " + lo + " and " + hi);
  return n;
}
function fields(o, allowed) {
  check(o && typeof o === "object" && !Array.isArray(o), "Expected a JSON object");
  for (const k of Object.keys(o)) check(allowed.includes(k), "Unknown option " + k);
}
function tuple(v, n, key) {
  check(Array.isArray(v) && v.length === n, key + " needs " + n + " numbers");
  for (const value of v) range(value, 0, 1, key);
}
function normalize(config, seconds) {
  fields(config, [
    "video",
    "refs",
    "start",
    "duration",
    "intro",
    "outro",
    "poster",
    "accent",
    "focus",
    "highlights",
    "quality",
    "webpSize",
    "webpFps",
  ]);
  const o = {
    start: 0,
    intro: 2,
    outro: 0.5,
    accent: "#e1fc65",
    highlights: [],
    focus: [[0, 0.5, 0.5]],
    quality: 82,
    webpSize: 480,
    webpFps: 10,
    ...config,
  };
  range(o.start, 0, seconds, "start");
  const available = seconds - o.start;
  o.duration = range(o.duration ?? Math.min(available, 30), 0.5, Math.min(available, 30), "duration");
  o.poster = range(o.poster ?? o.duration * 0.8, 0, o.duration - 1 / FPS, "poster");
  range(o.intro, 1, 5, "intro");
  range(o.outro, 0.25, 3, "outro");
  check(/^#[0-9a-f]{6}$/i.test(o.accent), "accent must be #RRGGBB");
  range(o.quality, 1, 100, "quality");
  range(o.webpSize, 240, SIDE, "webpSize");
  range(o.webpFps, 4, FPS, "webpFps");
  check([o.quality, o.webpSize, o.webpFps].every(Number.isInteger), "WebP settings must be integers");
  check(Array.isArray(o.refs) && o.refs.length >= 2 && o.refs.length <= 6, "Provide 2 to 6 references");
  o.refs = o.refs.map((item) => {
    const r = typeof item === "string" ? { file: item } : item;
    fields(r, ["file", "weight", "fit", "crop", "focus", "zoom", "matte"]);
    const ref = {
      weight: 1,
      fit: "cover",
      crop: [0, 0, 1, 1],
      focus: [0.5, 0.5],
      zoom: 1,
      matte: "#e9e1d7",
      ...r,
    };
    check(typeof ref.file === "string" && ref.file.length, "Missing reference file");
    range(ref.weight, 0.5, 2, "weight");
    range(ref.zoom, 1, 5, "zoom");
    check(["cover", "contain"].includes(ref.fit), "fit must be cover or contain");
    check(/^#[0-9a-f]{6}$/i.test(ref.matte), "matte must be #RRGGBB");
    tuple(ref.focus, 2, "reference focus");
    tuple(ref.crop, 4, "crop");
    const [x, y, w, h] = ref.crop;
    check(w > 0 && h > 0 && x + w <= 1 && y + h <= 1, "crop must fit inside the reference");
    return ref;
  });
  for (const [key, count] of [
    ["focus", 3],
    ["highlights", 2],
  ]) {
    const list = o[key];
    check(Array.isArray(list) && (key !== "focus" || list.length), key + " needs an array");
    let last = -1;
    for (const row of list) {
      check(Array.isArray(row) && row.length === count, "Invalid " + key + " row");
      range(row[0], 0, o.duration, key + " time");
      check(row[0] > last, key + " times must increase");
      last = row[0];
      if (key === "focus") tuple(row.slice(1), 2, "video focus");
      else
        check(Number.isInteger(row[1]) && row[1] >= 0 && row[1] <= o.refs.length, "Invalid reference number");
    }
  }
  return o;
}
function focusAt(keys, t) {
  const i = keys.findIndex((k) => k[0] >= t);
  if (i <= 0) return keys[i === 0 ? 0 : keys.length - 1].slice(1);
  const [a, x, y] = keys[i - 1],
    [b, u, v] = keys[i],
    f = smooth(a, b, t);
  return [mix(x, u, f), mix(y, v, f)];
}
function activeAt(o, t) {
  if (!o.highlights.length) return Math.min(o.refs.length - 1, Math.floor((t / o.duration) * o.refs.length));
  return (o.highlights.findLast(([time]) => t >= time)?.[1] ?? 0) - 1;
}
function layout(refs) {
  const gap = 7,
    span = 1032,
    total = refs.reduce((a, r) => a + r.weight, 0);
  let left = 24;
  return refs.map((r, j) => {
    const width = ((span - (refs.length - 1) * gap) * r.weight) / total;
    check(width >= 90, "Card too narrow. Reduce the difference between weights.");
    const x = left + width / 2;
    left += width + gap;
    return { x, width, offset: (j / (refs.length - 1)) * 2 - 1 };
  });
}
// Source coordinates are fractions of the original. Focus is relative to the crop.
function picture(g, im, x, y, w, h, { crop = [0, 0, 1, 1], focus = [0.5, 0.5], zoom = 1, fit, matte } = {}) {
  const [u, v, cw, ch] = crop,
    iw = im.width * cw,
    ih = im.height * ch;
  let sx = u * im.width,
    sy = v * im.height;
  if (fit === "contain") {
    const z = Math.min(w / iw, h / ih),
      dw = iw * z,
      dh = ih * z;
    g.fillStyle = matte;
    g.fillRect(x, y, w, h);
    g.drawImage(im, sx, sy, iw, ih, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh);
    return;
  }
  const scale = Math.max(w / iw, h / ih) * zoom,
    sw = w / scale,
    sh = h / scale;
  sx += Math.max(0, Math.min(iw - sw, iw * focus[0] - sw / 2));
  sy += Math.max(0, Math.min(ih - sh, ih * focus[1] - sh / 2));
  g.drawImage(im, sx, sy, sw, sh, x, y, w, h);
}
function renderer(o, imgs, still) {
  const c = createCanvas(SIDE, SIDE),
    g = c.getContext("2d"),
    slots = layout(o.refs),
    accent = o.accent;
  // The player label and progress describe the source excerpt, excluding the UI transitions.
  const seconds = Math.round(o.duration),
    label = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
  function box(x, y, w, h, r) {
    g.beginPath();
    g.roundRect(x, y, w, h, r);
  }
  function fill(color) {
    g.fillStyle = color;
    g.fill();
  }
  function line(color, w) {
    g.strokeStyle = color;
    g.lineWidth = w;
    g.stroke();
  }
  function disk(x, y, r, color) {
    g.beginPath();
    g.arc(x, y, r, 0, 2 * Math.PI);
    fill(color);
  }
  function tri(x, y, r, color) {
    g.beginPath();
    g.moveTo(x - r * 0.6, y - r);
    g.lineTo(x + r, y);
    g.lineTo(x - r * 0.6, y + r);
    g.closePath();
    fill(color);
  }
  function drawCard({ x, y, angle, width }, j, open, active) {
    const on = open > 0.6 && active === j,
      w = width * (1 - 0.065 * open),
      h = 228 - 69 * open;
    g.save();
    g.translate(x, y);
    g.rotate(angle);
    if (on) g.translate(0, -8);
    if (open > 0.8 && !on && active >= 0) g.globalAlpha = 0.78;
    g.shadowColor = "#000b";
    g.shadowBlur = 18;
    g.shadowOffsetY = 7;
    box(-w / 2, -h / 2, w, h, 19);
    fill(on ? accent : "#ebebdf");
    g.shadowColor = "transparent";
    g.save();
    box(-w / 2 + 4, -h / 2 + 4, w - 8, h - 8, 16);
    g.clip();
    picture(g, imgs[j], -w / 2 + 4, -h / 2 + 4, w - 8, h - 8, o.refs[j]);
    g.restore();
    if (on) {
      box(-w / 2 + 3, -h / 2 + 3, w - 6, h - 6, 16);
      line(accent, 7);
    }
    g.restore();
  }
  return function draw(time, im) {
    // Keep the fan and pulse choreography on a two-second design timeline.
    const t = (time * 2) / o.intro,
      clip = Math.max(0, Math.min(o.duration, time - o.intro));
    // The last sampled frame precedes the nominal end, even for an exact frame count.
    const last = (Math.round((o.intro + o.duration + o.outro) * FPS) - 1) / FPS;
    const tail = (time - o.intro - o.duration) / (last - o.intro - o.duration);
    const open = smooth(0.66 * o.intro, o.intro + 0.1, time) * (1 - smooth(-0.16, 0.95, tail));
    const fade = smooth(0.86 * o.intro, o.intro + 0.06, time) * (1 - smooth(0.08, 0.95, tail));
    const active = activeAt(o, clip);
    g.fillStyle = "#111518";
    g.fillRect(0, 0, 1080, 1080);
    const bottom = 636 + 144 * open;
    g.save();
    box(0, 0, 1080, bottom, 0);
    g.clip();
    picture(g, still, 0, 0, 1080, bottom, { focus: focusAt(o.focus, o.poster) });
    g.globalAlpha = fade;
    picture(g, im, 0, 0, 1080, bottom, { focus: focusAt(o.focus, clip) });
    g.restore();
    const shade = g.createLinearGradient(0, bottom - 153, 0, bottom);
    shade.addColorStop(0, "rgba(5,8,11,0)");
    shade.addColorStop(1, "rgba(5,8,11,0.87)");
    g.fillStyle = shade;
    g.fillRect(0, bottom - 153, 1080, 153);
    g.lineCap = "round";
    g.lineJoin = "round";
    g.save();
    g.translate(0, bottom - 51);
    if (open < 0.5) tri(51, 0, 17, "white");
    else {
      g.fillStyle = "white";
      g.fillRect(40, -13, 7, 26);
      g.fillRect(54, -13, 7, 26);
    }
    const progress = mix(o.poster / o.duration, clip / o.duration, fade),
      px = 96 + 824 * progress;
    box(96, -3, 824, 6, 3);
    fill("#ffffff66");
    box(96, -3, Math.max(6, px - 96), 6, 3);
    fill(accent);
    disk(px, 0, 8, accent);
    g.font = "bold 27px Helvetica, Arial, sans-serif";
    g.fillStyle = "white";
    g.textAlign = "right";
    g.fillText(label, 1040, 10);
    g.restore();
    g.save();
    g.translate(0, open * 144);
    let bg = g.createLinearGradient(0, 636, 0, 1080);
    bg.addColorStop(0, "#1d2326");
    bg.addColorStop(1, "#090c10");
    g.fillStyle = bg;
    g.fillRect(0, 636, 1080, 444);
    const pos = slots.map(({ x, width, offset }) => ({
      x,
      width,
      y:
        898 +
        offset ** 2 * 32 -
        101 * open -
        14 * Math.sin(Math.PI * smooth((offset + 1) * 0.22, (offset + 1) * 0.22 + 0.7, t)),
      angle: offset * 0.088 * (1 - open),
    }));
    g.save();
    g.globalAlpha = 1 - open;
    for (let j = 0; j < pos.length; j++) {
      let { x, y } = pos[j],
        a = y - 119 + 40 * open;
      function path(u) {
        return [mix(x, 540, ease(u)), mix(a, 640, u)];
      }
      g.beginPath();
      for (let n = 0; n <= 50; n++) g.lineTo(...path(n / 50));
      line(accent + "aa", 3);
      disk(x, a, 6, accent);
      let f = step(0.24 + (j * 0.34) / (pos.length - 1), 1.26 + (j * 0.34) / (pos.length - 1), t);
      if (f > 0 && f < 1) {
        let [xx, yy] = path(f);
        disk(xx, yy, 12, accent + "44");
        disk(xx, yy, 6, accent);
      }
    }
    g.restore();
    pos.forEach((p, j) => drawCard(p, j, open, active));
    g.save();
    g.translate(540, 651);
    g.globalAlpha = 1 - open;
    const z = 1 + 0.1 * Math.sin(Math.PI * smooth(1.05, 1.66, t));
    g.scale(z, z);
    disk(0, 0, 50, "#101417");
    disk(0, 0, 43, accent);
    g.beginPath();
    g.moveTo(0, 19);
    g.lineTo(0, -18);
    g.moveTo(-17, -2);
    g.lineTo(0, -19);
    g.lineTo(17, -2);
    line("#111820", 8);
    g.restore();
    g.restore();
    return c;
  };
}

function probe(video) {
  const text = execFileSync(
    "ffprobe",
    [
      "-v",
      "error",
      "-select_streams",
      "v:0",
      "-show_entries",
      "stream=duration:format=duration",
      "-of",
      "json",
      video,
    ],
    { encoding: "utf8" },
  );
  const info = JSON.parse(text);
  check(info.streams.length, "No video stream");
  const duration = Number(info.streams[0].duration) || Number(info.format.duration);
  check(Number.isFinite(duration) && duration > 0, "Cannot determine video duration");
  return duration;
}
const base = ["-nostdin", "-v", "error"];
function frameFiles(video, o, dir, preview) {
  // Decode the selected interval once, keeping only the current frame in memory.
  const scale = "scale=1152:1152:force_original_aspect_ratio=decrease:flags=lanczos";
  const read = (at, duration, target) =>
    execFileSync("ffmpeg", [
      ...base,
      "-ss",
      String(at),
      "-i",
      video,
      "-map",
      "0:v:0",
      ...(duration ? ["-t", String(duration)] : ["-frames:v", "1"]),
      "-vf",
      "fps=" + FPS + "," + scale,
      "-q:v",
      "1",
      path.join(dir, target),
    ]);
  if (preview) {
    read(o.start + o.poster, 0, "poster.jpg");
    read(o.start + o.duration / 2, 0, "playing.jpg");
    return ["poster.jpg", "playing.jpg"].map((file) => path.join(dir, file));
  }
  read(o.start, o.duration, "%04d.jpg");
  const files = fs
    .readdirSync(dir)
    .filter((file) => file.endsWith(".jpg"))
    .sort()
    .map((file) => path.join(dir, file));
  check(files.length >= Math.floor(o.duration * FPS) - 1, "Too few frames in the selected interval");
  return files;
}
async function encode(video, o, files, draw, dir, audio) {
  const movie = path.join(dir, "cover.mp4"),
    duration = o.intro + o.duration + o.outro;
  async function* frames() {
    let previous = -1,
      img;
    for (let i = 0; i < Math.round(duration * FPS); i++) {
      const idx = Math.max(0, Math.min(files.length - 1, Math.round(i - o.intro * FPS)));
      if (idx !== previous) {
        img = await loadImage(files[idx]);
        previous = idx;
      }
      yield Buffer.from(draw(i / FPS, img).data());
    }
  }
  const sound = audio
    ? [
        "-ss",
        String(o.start),
        "-t",
        String(o.duration),
        "-i",
        video,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0?",
        "-af",
        "adelay=" + Math.round(o.intro * 1000) + ":all=1,apad",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
      ]
    : [];
  const ff = spawn(
    "ffmpeg",
    [
      ...base,
      "-f",
      "rawvideo",
      "-pix_fmt",
      "rgba",
      "-s",
      SIDE + "x" + SIDE,
      "-r",
      String(FPS),
      "-i",
      "pipe:0",
      ...sound,
      "-t",
      String(duration),
      "-c:v",
      "libx264",
      "-crf",
      "15",
      "-pix_fmt",
      "yuv420p",
      "-movflags",
      "+faststart",
      movie,
    ],
    { stdio: ["pipe", "ignore", "inherit"] },
  );
  try {
    const [[code]] = await Promise.all([once(ff, "close"), pipeline(frames(), ff.stdin)]);
    check(code === 0, "FFmpeg encoding failed with code " + code);
  } catch (error) {
    ff.kill();
    throw error;
  }
  execFileSync(
    "python3",
    [
      path.join(__dirname, "render_video_cover.py"),
      movie,
      "--prefix",
      path.join(dir, "cover"),
      "--loop-poster",
      "--fps",
      String(o.webpFps),
      "--max-side",
      String(o.webpSize),
      "--quality",
      String(o.quality),
    ],
    { stdio: "inherit" },
  );
}
const usage = `Usage: node render_reference_cover.cjs --prefix output/name
  (--video result.mp4 --ref one.png --ref two.png [--ref ...] | --config settings.json)
  [--preview] [--mute] [--force]

2–6 reference cards. JSON paths resolve from the config file.
--preview writes only -poster.png and -playing.png.
Full export writes .mp4 and -1.webp. See references/reference-video-cover.md.`;
async function main() {
  const { values: a } = parseArgs({
    options: {
      video: { type: "string" },
      ref: { type: "string", multiple: true },
      config: { type: "string" },
      prefix: { type: "string" },
      preview: { type: "boolean" },
      mute: { type: "boolean" },
      force: { type: "boolean" },
      help: { type: "boolean" },
    },
  });
  if (a.help) return console.log(usage);
  check(a.prefix && (!a.config || (!a.video && !a.ref)), usage);
  const config = a.config ? JSON.parse(fs.readFileSync(a.config, "utf8")) : { video: a.video, refs: a.ref };
  const root = a.config ? path.dirname(path.resolve(a.config)) : process.cwd();
  check(typeof config?.video === "string" && config.video, usage);
  const video = path.resolve(root, config.video);
  const o = normalize(config, probe(video));
  const refs = o.refs.map((r) => path.resolve(root, r.file));
  const prefix = path.resolve(a.prefix),
    exts = a.preview ? ["-poster.png", "-playing.png"] : [".mp4", "-1.webp"];
  const inputs = [video, ...refs].map((f) => fs.realpathSync(f));
  for (const ext of exts) {
    const file = prefix + ext;
    if (fs.existsSync(file)) {
      check(!inputs.includes(fs.realpathSync(file)), "Output would overwrite an input: " + file);
    }
    check(a.force || !fs.existsSync(file), file + " exists. Pass --force to replace.");
  }
  layout(o.refs);
  const images = await Promise.all(refs.map((file) => loadImage(fs.readFileSync(file))));
  fs.mkdirSync(path.dirname(prefix), { recursive: true });
  const dir = fs.mkdtempSync(path.join(path.dirname(prefix), ".reference-cover-"));
  try {
    const files = frameFiles(video, o, dir, a.preview);
    const still = await loadImage(
      files[a.preview ? 0 : Math.min(files.length - 1, Math.round(o.poster * FPS))],
    );
    const draw = renderer(o, images, still);
    if (a.preview) {
      fs.writeFileSync(path.join(dir, "cover-poster.png"), draw(0, still).toBuffer("image/png"));
      fs.writeFileSync(
        path.join(dir, "cover-playing.png"),
        draw(o.intro + o.duration / 2, await loadImage(files[1])).toBuffer("image/png"),
      );
    } else await encode(video, o, files, draw, dir, !a.mute);
    for (const ext of exts) {
      fs.renameSync(path.join(dir, "cover" + ext), prefix + ext);
      console.log(prefix + ext);
    }
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}
if (require.main === module)
  main().catch((error) => {
    console.error(error.message);
    process.exitCode = 1;
  });
module.exports = { normalize, layout, focusAt, activeAt, renderer };
