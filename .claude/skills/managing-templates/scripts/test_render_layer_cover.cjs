const test = require("node:test");
const assert = require("node:assert/strict");
const { createCanvas } = require("@napi-rs/canvas");
const { autoGrid, validate, makeRenderer } = require("./render_layer_cover.cjs");

test("automatic grids keep every card in bounds and separate", () => {
  for (const n of [2, 4, 5, 17, 18, 20]) {
    const slots = autoGrid(n);
    assert.equal(slots.length, n);
    const data = Array(n).fill({ width: 40, height: 40, x: 0, y: 0 });
    validate(data, data, slots);
    slots.forEach(([x, y, w, h], i) => {
      for (const [a, b] of slots.slice(0, i))
        assert.ok(Math.abs(a - x) >= w || Math.abs(b - y) >= h);
    });
  }
});
test("reject missing files, mismatched crops and transformed layers", () => {
  const bg = { x: 0, y: 0, width: 100, height: 100 },
    part = { x: 20, y: 10, width: 10, height: 20 };
  const data = [bg, part],
    slots = autoGrid(2);
  assert.throws(() => validate(data, [bg], slots), /one PNG/);
  assert.throws(() => validate(data, [part, bg], slots), /dimensions/);
  assert.throws(() => validate([bg, { ...part, rotation: 15 }], data, slots), /unedited/);
});
test("a loop starts and ends on the source, with each PNG isolated in the grid", () => {
  function solid(w, h, color) {
    const c = createCanvas(w, h),
      g = c.getContext("2d");
    g.fillStyle = color;
    g.fillRect(0, 0, w, h);
    return c;
  }
  const data = [
    { x: 0, y: 0, width: 200, height: 100 },
    { x: 80, y: 30, width: 40, height: 40 },
  ];
  const slots = autoGrid(2);
  const render = makeRenderer(
    solid(200, 100, "blue"),
    [solid(200, 100, "red"), solid(40, 40, "lime")],
    data,
    slots,
    "",
    new Set(),
  );
  const pixel = (t, x, y) => Array.from(render(t).getContext("2d").getImageData(x, y, 1, 1).data);
  assert.deepEqual(pixel(0, 540, 540), [0, 0, 255, 255]);
  assert.deepEqual(pixel(6.79, 540, 540), pixel(0, 540, 540));
  assert.deepEqual(pixel(4, ...slots[0]), [255, 0, 0, 255]);
  assert.deepEqual(pixel(4, ...slots[1]), [0, 255, 0, 255]);
});

test("preview and full exports never overwrite source or layer files", (t) => {
  const fs = require("node:fs");
  const path = require("node:path");
  const { spawnSync } = require("node:child_process");
  const dir = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "layer-cover-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  fs.mkdirSync(path.join(dir, "layers"));
  for (const file of ["poster-source.png", "poster-1.webp", "layers/layer.png"])
    fs.writeFileSync(path.join(dir, file), "original");
  fs.writeFileSync(path.join(dir, "layout.json"), "[]");
  fs.linkSync(path.join(dir, "layers/layer.png"), path.join(dir, "alias-grid.png"));
  for (const [source, prefix, preview] of [
    ["poster-source.png", "poster", true],
    ["poster-1.webp", "poster", false],
    ["poster-source.png", "alias", true],
  ]) {
    const result = spawnSync(process.execPath, [
      require.resolve("./render_layer_cover.cjs"), "--source", source, "--prefix", prefix,
      "--layers", "layers", "--layout", "layout.json", ...(preview ? ["--preview"] : []),
    ], { cwd: dir, encoding: "utf8" });
    assert.match(result.stderr, /overwrite an input/);
    assert.equal(fs.readFileSync(path.join(dir, source), "utf8"), "original");
  }
  assert.ok(!fs.existsSync(path.join(dir, "alias-source.png")));
});
