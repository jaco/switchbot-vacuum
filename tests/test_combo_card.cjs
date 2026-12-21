// Run with node --test tests/test_combo_card.cjs. No browser or HA required.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
let Card;
const context = {
  HTMLElement: class {},
  customElements: { define: (_, cls) => { Card = cls; } },
  window: {},
};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,
  "../custom_components/switchbot_vacuum/frontend/combo-carpet-editor.js"), "utf8"), context);

function card() {
  const c = Object.create(Card.prototype);
  c.config = { entity: "vacuum.test" };
  c.hassValue = { states: { "vacuum.test": { state: "docked" } } };
  c.data = { map_id: "map", revision: "rev", rectangles: [
    { marker_id: "CARPET_000", type: "light", left: 10, top: 20, right: 30, bottom: 40 }
  ] };
  c.index = -1; c.mode = "select"; c.draft = null;
  c.render = () => {};
  c.svg = { getBoundingClientRect: () => ({ left: 50, top: 100, width: 200, height: 400 }),
    setPointerCapture: () => {} };
  c.$ = () => ({ value: "dark" });
  return c;
}
function pointer(x, y, dataset = {}) {
  return { clientX: 50 + x * 2, clientY: 100 + y * 4, pointerId: 1,
    target: { dataset }, preventDefault() {} };
}

test("move and resize use map percentages without changing the source", () => {
  const c = card();
  c.down(pointer(20, 30, { index: "0" }));
  c.move(pointer(25, 35)); c.up(pointer(25, 35));
  assert.equal(c.draft.left, 15); assert.equal(c.data.rectangles[0].left, 10);
  c.down(pointer(35, 45, { index: "0", handle: "rb" }));
  c.move(pointer(50, 55)); c.up(pointer(50, 55));
  assert.equal(c.draft.right, 50); assert.equal(c.draft.bottom, 55);
  assert.ok(c.dirty());
  c.cancel(); assert.equal(c.dirty(), false);
});

test("draw stays local until explicit save", async () => {
  const c = card();
  const calls = [];
  c.hassValue.callService = async (...args) => calls.push(args);
  c.load = async () => {};
  c.mode = "draw";
  c.down(pointer(60, 70)); c.move(pointer(80, 90)); c.up(pointer(80, 90));
  assert.equal(calls.length, 0); assert.ok(c.dirty());
  await c.save();
  assert.equal(calls.length, 1);
  assert.equal(calls[0][2].operation, "add");
  assert.equal(calls[0][2].carpet_type, "dark");
  assert.equal(calls[0][2].revision, "rev");
});

test("undocked and ambiguous saves cannot be retried", async () => {
  const c = card(); c.select(0); c.mode = "remove";
  let calls = 0;
  c.hassValue.callService = async () => { calls++; throw new Error("timeout"); };
  c.hassValue.states["vacuum.test"].state = "cleaning";
  await c.save(); assert.equal(calls, 0);
  c.hassValue.states["vacuum.test"].state = "docked";
  await c.save(); await c.save();
  assert.equal(calls, 1); assert.ok(c.uncertain);
});
