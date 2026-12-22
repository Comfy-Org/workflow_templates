const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"),
  path = require("node:path"),
  os = require("node:os");
const { execFileSync } = require("node:child_process");
const { createCanvas } = require("@napi-rs/canvas");
const { normalize, layout, focusAt, activeAt, renderer } = require("./render_reference_cover.cjs");
const preset = require("../assets/reference-cover-mouse.json");
const config = (overrides = {}) => normalize({ refs: ["a", "b"], ...overrides }, 8);
test("two to six cards stay in reading order with equal margins", () => {
  for (let n = 2; n <= 6; n++) {
    const o = config({ refs: Array(n).fill("a") });
    const slots = layout(o.refs);
    let right = 17;
    for (const card of slots) {
      assert.ok(Math.abs(card.x - card.width / 2 - right - 7) < 1e-6);
      right = card.x + card.width / 2;
    }
    assert.ok(Math.abs(right - 1056) < 1e-6);
    assert.equal(activeAt(o, 0), 0);
    assert.equal(activeAt(o, 8), n - 1);
  }
});
test("mouse example follows the hole, the bar and the final bite", () => {
  const o = normalize(preset, 8.04);
  assert.equal(layout(o.refs).length, 5);
  assert.deepEqual(focusAt(o.focus, 4), [0.24, 0.5]);
  assert.deepEqual(
    [4, 5, 7].map((t) => activeAt(o, t)),
    [2, 3, 0],
  );
  assert.deepEqual(
    focusAt(
      [
        [0, 0, 1],
        [2, 1, 0],
      ],
      1,
    ),
    [0.5, 0.5],
  );
  assert.equal(
    activeAt(
      config({
        highlights: [
          [0, 1],
          [1, 0],
        ],
      }),
      1,
    ),
    -1,
  );
});
test("reject invalid paths through the timeline, crop rectangle and settings", () => {
  for (const overrides of [
    { refs: ["a"] },
    { refs: Array(7).fill("x") },
    { refs: ["a", { file: "b", crop: [0.6, 0, 0.6, 1] }] },
    {
      focus: [
        [0, 0, 0],
        [0, 1, 1],
      ],
    },
    { highlights: [[0, 3]] },
    { highlights: [[9, 1]] },
    { duration: 6, start: 4 },
    { accent: "lime" },
    { webpFps: 0 },
    { poster: 8 },
    { postre: 2 },
  ])
    assert.throws(() => config(overrides));
  assert.throws(() =>
    layout(config({ refs: [{ file: "a", weight: 0.5 }, ...Array(5).fill({ file: "b", weight: 2 })] }).refs),
  );
});
function solid(color, w = 80, h = 40) {
  const image = createCanvas(w, h),
    g = image.getContext("2d");
  g.fillStyle = color;
  g.fillRect(0, 0, w, h);
  return image;
}
test("poster returns at loop boundary and playback uses the clip", () => {
  const o = config(),
    still = solid("red"),
    clip = solid("blue", 32, 64);
  const draw = renderer(o, [still, clip], still);
  const at = (t) => Buffer.from(draw(t, clip).data());
  const first = at(0);
  assert.ok(first.equals(at(o.intro + o.duration + o.outro)));
  const pixel = (100 * 1080 + 540) * 4;
  assert.deepEqual([...first.subarray(pixel, pixel + 4)], [255, 0, 0, 255]);
  assert.deepEqual([...at(4).subarray(pixel, pixel + 4)], [0, 0, 255, 255]);
});
test("CLI resolves paths relative to the config and guards existing previews", (t) => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "reference-cover-"));
  t.after(() => fs.rmSync(tmp, { recursive: true, force: true }));
  execFileSync("ffmpeg", [
    "-v",
    "error",
    "-f",
    "lavfi",
    "-i",
    "color=c=blue:s=90x160:d=1",
    path.join(tmp, "sample.mp4"),
  ]);
  for (const color of ["red", "green"])
    fs.writeFileSync(path.join(tmp, color + ".png"), solid(color).toBuffer("image/png"));
  const cfg = path.join(tmp, "clip.json"),
    prefix = path.join(tmp, "out", "trial");
  fs.writeFileSync(cfg, JSON.stringify({ video: "sample.mp4", refs: ["red.png", "green.png"] }));
  const run = () =>
    execFileSync(
      process.execPath,
      [path.join(__dirname, "render_reference_cover.cjs"), "--config", cfg, "--prefix", prefix, "--preview"],
      { stdio: "pipe" },
    );
  run();
  assert.deepEqual(fs.readdirSync(path.dirname(prefix)).sort(), ["trial-playing.png", "trial-poster.png"]);
  assert.throws(run, /exists/);
});

test("the last encoded frame returns to the poster even with a short outro", () => {
  for (const duration of [8, 7.98]) {
    const o = config({ duration, outro: 0.25 });
    const still = solid("red"), clip = solid("blue");
    const draw = renderer(o, [still, clip], still);
    const first = Buffer.from(draw(0, clip).data());
    const last = Math.round((o.intro + duration + o.outro) * 24) - 1;
    assert.ok(first.equals(Buffer.from(draw(last / 24, clip).data())));
  }
});

test("downsampling preserves the first poster as the final WebP frame", (t) => {
  for (const tool of ["cwebp", "webpmux"]) {
    if (require("node:child_process").spawnSync(tool, ["-version"]).error)
      return t.skip("Missing " + tool);
  }
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "reference-loop-"));
  t.after(() => fs.rmSync(tmp, { recursive: true, force: true }));
  const video = path.join(tmp, "sample.mp4");
  execFileSync("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=1", video]);
  const prefix = path.join(tmp, "trial");
  const cfg = path.join(tmp, "clip.json");
  const refs = ["red", "green"].map((color) => {
    const file = path.join(tmp, color + ".png");
    fs.writeFileSync(file, solid(color).toBuffer("image/png"));
    return file;
  });
  fs.writeFileSync(cfg, JSON.stringify({ video, refs, intro: 1, outro: 0.25, webpFps: 4, webpSize: 240 }));
  execFileSync(process.execPath, [
    require.resolve("./render_reference_cover.cjs"), "--config", cfg, "--prefix", prefix, "--mute",
  ], { stdio: "pipe" });
  const frame = (i) => {
    const file = path.join(tmp, i + ".webp");
    execFileSync("webpmux", ["-get", "frame", String(i), prefix + "-1.webp", "-o", file], { stdio: "pipe" });
    return fs.readFileSync(file);
  };
  const first = frame(1);
  assert.ok(!first.equals(frame(6)));
  assert.ok(first.equals(frame(9)));
});
