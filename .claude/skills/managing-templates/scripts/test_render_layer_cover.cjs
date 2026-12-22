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
