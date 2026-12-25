import test from "node:test";
import assert from "node:assert/strict";
import { releaseVelocity, decayStep } from "../static/scroll-physics.js";
import { ANCHOR, TextBuffer, endEdit, graphemes, chunks, tail } from "../static/text-sync.js";

test("suffix differences cover typing, autocorrection, replacement and deletion", () => {
  assert.deepEqual(endEdit("", "Hello"), { delete: 0, text: "Hello" });
  assert.deepEqual(endEdit("teh ", "the "), { delete: 3, text: "he " });
  assert.deepEqual(endEdit("café", "cafe"), { delete: 1, text: "e" });
  assert.deepEqual(endEdit("one two", "one"), { delete: 4, text: "" });
  assert.deepEqual(endEdit("dictated words", "dictated words"), { delete: 0, text: "" });
});

test("graphemes include combining marks, flags, skin tones and emoji sequences", () => {
  const text = "e\u0301🇬🇧👩🏽‍💻";
  assert.equal(graphemes(text).length, 3);
  assert.deepEqual(endEdit(text, "e\u0301🇬🇧"), { delete: 1, text: "" });
  assert.deepEqual(endEdit("e", "e\u0301"), { delete: 1, text: "e\u0301" });
});

test("buffer retains bounded context and reset cannot replay previous text", () => {
  const buffer = new TextBuffer();
  buffer.update("x".repeat(500));
  assert.equal(buffer.value.length, 96);
  assert.deepEqual(buffer.update(buffer.value + "!"), { delete: 0, text: "!" });
  buffer.reset();
  assert.deepEqual(buffer.update("new"), { delete: 0, text: "new" });
  assert.ok(tail("😀".repeat(500)).length <= 256);
});

test("dictation chunks preserve Unicode and respect UTF-16 payload limits", () => {
  const text = "😀Hello e\u0301 ".repeat(100);
  const parts = chunks(text);
  assert.equal(parts.join(""), text);
  assert.ok(parts.every(part => part.length <= 256 && !/[\uD800-\uDBFF]$/.test(part)));
});

test("momentum integration decays consistently at 60 and 120 Hz", () => {
  function simulate(dt) {
    let vx = 1, vy = -2, x = 0, y = 0;
    for (let t = 0; t < 1000 - 0.001; t += dt) {
      const step = decayStep(vx, vy, dt);
      x += step.dx; y += step.dy; vx = step.vx; vy = step.vy;
    }
    return { x, y, vx, vy };
  }
  const a = simulate(1000 / 60), b = simulate(1000 / 120);
  for (const key of Object.keys(a)) assert.ok(Math.abs(a[key] - b[key]) < 0.00001);
  assert.ok(a.vx < 0.03);
});

test("release speed fades during a pause and caps fast diagonal flicks", () => {
  const samples = [{ t: 0, x: 0, y: 0 }, { t: 16, x: 1000, y: 1000 }];
  const velocity = releaseVelocity(samples, 16);
  assert.ok(Math.abs(Math.hypot(velocity.vx, velocity.vy) - 12) < 0.00001);
  assert.equal(velocity.vx, velocity.vy);
  assert.equal(releaseVelocity(samples, 68).vy, velocity.vy / 2);
  assert.deepEqual(releaseVelocity(samples, 96), { vx: 0, vy: 0 });
});

test("slow releases retain their gain while a fast finish launches a stronger glide", () => {
  const velocity = releaseVelocity([{ t: 0, x: 0, y: 0 }, { t: 20, x: 0, y: 20 }], 20);
  assert.equal(velocity.vy, 1.2);
  assert.equal(velocity.vx, 0);

  const samples = [{ t: 0, x: 0, y: 0 }, { t: 40, x: 0, y: 8 }, { t: 80, x: 0, y: 16 }, { t: 100, x: 0, y: 76 }];
  const flick = releaseVelocity(samples, 100);
  assert.ok(Math.abs(flick.vy - 9.6) < 0.00001);
  assert.equal(flick.vx, 0);
});

// Small DOM/WebSocket harness runs the actual app handlers, with no browser or
// native input side effects. Browser/iPhone integration is a separate manual check.
class Element {
  constructor(id) {
    this.id = id; this.value = ""; this.hidden = false; this.disabled = false;
    this.selectionStart = this.selectionEnd = 0; this.dataset = {};
    this.listeners = new Map(); this.attributes = new Map(); this.textContent = "";
    this.classes = new Set();
    this.classList = {
      add: name => this.classes.add(name), remove: name => this.classes.delete(name),
      toggle: (name, on) => on ? this.classes.add(name) : this.classes.delete(name),
    };
    this.style = { setProperty() {} };
  }
  addEventListener(type, callback) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(callback);
  }
  emit(type, detail = {}) {
    const event = { cancelable: true, defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; }, ...detail };
    for (const callback of this.listeners.get(type) || []) callback(event);
    return event;
  }
  setAttribute(key, value) { this.attributes.set(key, value); }
  setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
  focus() { document.activeElement = this; }
  blur() {
    if (document.activeElement === this) { document.activeElement = null; this.emit("blur"); }
  }
  setPointerCapture() {}
}

let round = 0;
async function harness(horizontal = "scroll", touchInput = false, options = {}) {
  const saved = new Map();
  const install = (key, value) => {
    saved.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value });
  };
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element(id));
    return elements.get(id);
  };
  get("sensitivity").value = "1.5";
  const keyButtons = ["enter", "backspace", "escape", "tab", "left", "right", "up", "down"].map(key => {
    const button = get(`key-${key}`); button.dataset.key = key; return button;
  });
  const shortcuts = [..."ltwcvz"].map(key => {
    const button = get(`cmd-${key}`); button.dataset.shortcut = key; return button;
  });
  const clicks = ["left", "right"].map(key => {
    const button = get(`click-${key}`); button.dataset.click = key; return button;
  });
  const gestureButtons = ["mission_control", "app_expose", "previous_space", "next_space"].map(action => {
    const button = get(`gesture-${action}`); button.dataset.gesture = action; return button;
  });
  const controls = [...gestureButtons, ...keyButtons, ...shortcuts, ...clicks, get("keyboard"), get("search"), get("reset-buffer")];
  const doc = new Element("document");
  doc.hidden = false; doc.activeElement = null; doc.documentElement = get("root");
  doc.getElementById = get;
  doc.querySelector = query => query === "[data-click=left]" ? get("click-left") : null;
  doc.querySelectorAll = query => query === "[data-gesture]" ? gestureButtons : query === "[data-click]" ? clicks : query === "[data-key]" ? keyButtons : query === "[data-shortcut]" ? shortcuts : controls;
  const historyChanges = [], pairRequests = [];
  const win = new Element("window"); win.innerHeight = 844;
  win.history = { replaceState: (_state, _title, url) => { historyChanges.push(url); location.hash = ""; } };
  if (touchInput) win.ontouchstart = null;
  const timeouts = new Map(), intervals = new Map(), frames = new Map(); let timerId = 0, now = 0;
  install("performance", { now: () => now });
  class FakeSocket extends Element {
    static OPEN = 1; static CLOSING = 2; static instances = [];
    constructor(url) {
      super("socket"); this.url = url; this.readyState = 0; this.bufferedAmount = 0; this.sent = [];
      FakeSocket.instances.push(this);
    }
    send(raw) { this.sent.push(JSON.parse(raw)); }
    drop(code = 1000) { this.readyState = 3; this.emit("close", { code }); }
    open() {
      this.readyState = 1; this.emit("open");
      this.emit("message", { data: JSON.stringify({ type: "ready", epoch: `epoch-${FakeSocket.instances.length}`, time: Date.now(), protocol: 6 }) });
    }
  }
  const sessionToken = options.legacySessionToken || (options.storageDenied && options.token !== null ? (options.token || "test-token") : null);
  const session = new Map(sessionToken ? [["recline-token", sessionToken]] : []);
  install("document", doc); install("window", win); install("location", { protocol: options.protocol || "http:", host: "127.0.0.1:8765", hash: options.hash || "", pathname: "/", search: "" });
  install("sessionStorage", { getItem: key => session.get(key) ?? null, setItem: (k, v) => session.set(k, v), removeItem: k => session.delete(k) });
  const preferences = new Map([["recline-horizontal-mode", horizontal], ["recline-one-finger-scroll", options.oneFingerScroll || "false"]]);
  if (!options.storageDenied && options.token !== null) preferences.set("recline-token", options.token || "test-token");
  install("localStorage", {
    getItem: key => { if (options.storageDenied) throw new Error("Storage denied"); return preferences.get(key) ?? null; },
    setItem: (key, value) => { if (options.storageDenied) throw new Error("Storage denied"); preferences.set(key, value); },
    removeItem: key => { if (options.storageDenied) throw new Error("Storage denied"); preferences.delete(key); },
  });
  install("WebSocket", FakeSocket);
  if (options.hash) install("fetch", async (url, init) => {
    pairRequests.push({ url, code: JSON.parse(init.body).code, historyCleared: location.hash === "" });
    return { ok: !options.failure, status: options.failure || 200, json: async () => ({ token: "qr-test-token" }) };
  });
  install("setTimeout", (fn, delay) => { const id = ++timerId; timeouts.set(id, { fn, delay }); return id; });
  install("clearTimeout", id => timeouts.delete(id));
  install("setInterval", (fn, delay) => { const id = ++timerId; intervals.set(id, { fn, delay }); return id; });
  install("requestAnimationFrame", fn => { const id = ++timerId; frames.set(id, fn); return id; });
  install("cancelAnimationFrame", id => frames.delete(id));
  await import(`../static/app.js?test=${round++}`);
  for (let i = 0; i < 6; i++) await Promise.resolve();
  if (FakeSocket.instances[0]) FakeSocket.instances[0].open();
  return {
    get, doc, win, FakeSocket, intervals, historyChanges, pairRequests, preferences,
    get socket() { return FakeSocket.instances.at(-1); },
    events() { return this.socket.sent.filter(message => !["auth", "ping", "pause", "resume", "unpair"].includes(message.type)); },
    input(text, detail = {}) {
      const field = get("typing"); field.value = ANCHOR + text;
      field.setSelectionRange(field.value.length, field.value.length);
      field.emit("input", { inputType: "insertText", isComposing: false, ...detail });
    },
    tasks() {
      for (const [id, task] of [...timeouts]) {
        if (task.delay === 0) { timeouts.delete(id); task.fn(); }
      }
    },
    advance(dt) { now += dt; },
    frame(dt = 16) { now += dt; for (const [id, fn] of [...frames]) { frames.delete(id); fn(now); } },
    get frameCount() { return frames.size; },
    restore() {
      for (const [key, descriptor] of saved) {
        if (descriptor) Object.defineProperty(globalThis, key, descriptor);
        else delete globalThis[key];
      }
    },
  };
}

test("actual input handlers send immediate deltas and predictive replacements once", async () => {
  const h = await harness();
  try {
    h.input("teh"); h.input("the ", { inputType: "insertReplacementText" });
    assert.deepEqual(h.events().map(({ type, delete: remove, text }) => ({ type, remove, text })), [
      { type: "edit", remove: 0, text: "teh" }, { type: "edit", remove: 2, text: "he " },
    ]);
    h.input("the ");
    assert.equal(h.events().length, 2);
  } finally { h.restore(); }
});

test("composition commits once regardless of final input/compositionend ordering", async () => {
  const h = await harness();
  try {
    const field = h.get("typing");
    field.emit("compositionstart"); h.input("に", { isComposing: true });
    h.input("日本語", { isComposing: true }); assert.equal(h.events().length, 0);
    field.emit("compositionend"); h.input("日本語"); h.tasks();
    assert.equal(h.events().length, 1);
    assert.equal(h.events()[0].text, "日本語");
    field.emit("compositionstart"); h.input("日本語中文", { isComposing: true });
    field.emit("compositionend"); h.tasks(); h.input("日本語中文");
    assert.equal(h.events().length, 2);
    assert.equal(h.events()[1].text, "中文");
  } finally { h.restore(); }
});

test("remote focus change cancels unfinished composition without replay", async () => {
  const h = await harness();
  try {
    const field = h.get("typing");
    field.emit("compositionstart"); h.input("未確定", { isComposing: true });
    h.get("search").emit("click");
    field.emit("compositionend"); h.input("未確定"); h.tasks();
    assert.deepEqual(h.events().map(e => e.type), ["shortcut"]);
    field.emit("beforeinput", { inputType: "insertText" });
    h.input("fresh"); assert.equal(h.events().at(-1).text, "fresh");
  } finally { h.restore(); }
});

test("empty-buffer native backspace, Return and toolbar emoji deletion", async () => {
  const h = await harness();
  try {
    const field = h.get("typing");
    const before = field.emit("beforeinput", { inputType: "deleteContentBackward" });
    assert.equal(before.defaultPrevented, true);
    assert.equal(h.events().at(-1).key, "backspace");
    h.input("hi👩🏽‍💻"); h.get("key-backspace").emit("click");
    assert.equal(h.events().at(-1).delete, 1);
    assert.equal(h.events().at(-1).text, "");
    assert.equal(field.value, ANCHOR + "hi");
    field.emit("beforeinput", { inputType: "insertLineBreak" });
    assert.equal(h.events().at(-1).key, "enter");
    assert.equal(field.value, ANCHOR);
    field.value = ""; field.emit("input", { isComposing: false });
    assert.equal(h.events().at(-1).key, "backspace");
  } finally { h.restore(); }
});

test("click, caret movement, shortcuts and reconnect reset typing context", async () => {
  const h = await harness();
  try {
    h.input("old"); h.get("click-left").emit("click"); h.input("new");
    assert.equal(h.events().at(-1).delete, 0);
    const field = h.get("typing"); field.focus(); field.setSelectionRange(1, 1);
    h.doc.emit("selectionchange"); h.input("after caret");
    assert.equal(h.events().at(-1).delete, 0);
    h.get("cmd-z").emit("click"); h.input("after undo");
    assert.equal(h.events().at(-1).delete, 0);
    h.doc.hidden = true; h.doc.emit("visibilitychange");
    assert.equal(field.value, ANCHOR);
    h.socket.drop(4008); h.doc.hidden = false; h.doc.emit("visibilitychange"); h.socket.open();
    assert.equal(h.events().length, 0);
    h.input("after reconnect");
    assert.equal(h.events()[0].seq, 1);
    assert.equal(h.events()[0].delete, 0);
    assert.equal(h.events()[0].text, "after reconnect");
  } finally { h.restore(); }
});

test("congested connection drops input and clears context", async () => {
  const h = await harness();
  try {
    h.socket.bufferedAmount = 20000; h.input("never sent");
    assert.equal(h.events().length, 0);
    assert.equal(h.get("typing").value, ANCHOR);
    assert.equal(h.get("keyboard").disabled, true);
    assert.equal(h.socket.readyState, h.FakeSocket.OPEN);
  } finally { h.restore(); }
});

test("a hidden page pauses input and resumes the same connection after the Mac acknowledges", async () => {
  const h = await harness();
  try {
    const socket = h.socket;
    h.input("before");
    h.doc.hidden = true;
    h.doc.emit("visibilitychange");
    h.win.emit("pagehide");
    h.advance(30_000);
    for (const { fn } of h.intervals.values()) fn();
    assert.equal(socket.readyState, h.FakeSocket.OPEN);
    assert.deepEqual(socket.sent.map(message => message.type), ["auth", "edit", "pause"]);
    assert.equal(h.get("typing").value, ANCHOR);

    h.doc.hidden = false;
    h.doc.emit("visibilitychange");
    h.win.emit("pageshow");
    assert.equal(h.FakeSocket.instances.length, 1);
    const resume = socket.sent.at(-1);
    assert.equal(resume.type, "resume");
    assert.equal(h.get("typing").disabled, true);
    socket.emit("message", { data: JSON.stringify({ type: "resumed", id: resume.id, time: Date.now() }) });
    assert.equal(h.get("typing").disabled, false);
    h.input("after");
    assert.deepEqual(h.events().map(({ text, seq, epoch }) => [text, seq, epoch]), [
      ["before", 1, "epoch-1"], ["after", 2, "epoch-1"],
    ]);
  } finally { h.restore(); }
});

test("late composition after reconnect cannot replay text from the old connection", async () => {
  const h = await harness();
  try {
    const field = h.get("typing");
    field.emit("compositionstart"); h.input("old composition", { isComposing: true });
    h.doc.hidden = true; h.doc.emit("visibilitychange");
    h.socket.drop(4008); h.doc.hidden = false; h.doc.emit("visibilitychange"); h.socket.open();
    field.emit("compositionend");
    h.input("old composition", { inputType: "insertFromComposition" }); h.tasks();
    assert.equal(h.events().length, 0);
    field.emit("beforeinput", { inputType: "insertText" }); h.input("new");
    assert.equal(h.events().length, 1);
    assert.equal(h.events()[0].text, "new");
  } finally { h.restore(); }
});

test("tap thresholds, frame batching, two-finger tap/scroll and cancelled gestures", async () => {
  const h = await harness();
  try {
    const pad = h.get("trackpad");
    const point = (id, x, y) => ({ pointerId: id, pointerType: "touch", clientX: x, clientY: y });
    pad.emit("pointerdown", point(1, 10, 10)); pad.emit("pointermove", point(1, 12, 11));
    pad.emit("pointerup", point(1, 12, 11)); assert.equal(h.events().at(-1).button, "left");
    pad.emit("pointerdown", point(1, 10, 10)); pad.emit("pointermove", point(1, 20, 10));
    pad.emit("pointermove", point(1, 30, 10));
    assert.deepEqual(h.events().slice(1).map(event => [event.type, event.dx]), [["move", 15], ["move", 15]]);
    pad.emit("pointerup", point(1, 30, 10)); assert.equal(h.events().length, 3);
    pad.emit("pointerdown", point(1, 10, 10)); pad.emit("pointerdown", point(2, 30, 10));
    pad.emit("pointerup", point(1, 10, 10)); pad.emit("pointerup", point(2, 30, 10));
    assert.equal(h.events().at(-1).button, "right");
    pad.emit("pointerdown", point(1, 10, 10)); pad.emit("pointerdown", point(2, 30, 10));
    pad.emit("pointermove", point(1, 10, 30)); pad.emit("pointermove", point(2, 30, 30));
    h.frame(); assert.equal(h.events().at(-1).type, "scroll"); assert.equal(h.events().at(-1).dy, 20);
    pad.emit("pointerup", point(1, 10, 30)); pad.emit("pointermove", point(2, 50, 50));
    h.frame(); pad.emit("pointerup", point(2, 50, 50));
    assert.equal(h.events().at(-1).type, "scroll");
    const count = h.events().length;
    pad.emit("pointerdown", point(1, 10, 10)); pad.emit("pointercancel", point(1, 10, 10));
    assert.equal(h.events().length, count);
  } finally { h.restore(); }
});

test("pinch sends native zoom phases; parallel movement keeps fractional scroll", async () => {
  const h = await harness();
  try {
    const pad = h.get("trackpad");
    const p = (id, x, y) => ({ pointerId: id, pointerType: "touch", clientX: x, clientY: y });
    pad.emit("pointerdown", p(1, 100, 100)); pad.emit("pointerdown", p(2, 200, 100));
    pad.emit("pointermove", p(1, 80, 100)); pad.emit("pointermove", p(2, 220, 100)); h.frame();
    pad.emit("pointermove", p(1, 100, 100)); pad.emit("pointermove", p(2, 200, 100)); h.frame();
    pad.emit("pointerup", p(1, 100, 100)); pad.emit("pointerup", p(2, 200, 100));
    assert.deepEqual(h.events().map(e => e.type), ["magnify", "magnify", "magnify", "magnify"]);
    assert.deepEqual(h.events().map(e => e.phase), ["began", "changed", "changed", "ended"]);
    assert.ok(h.events()[1].delta > 0 && h.events()[2].delta < 0);
    const beforeScroll = h.events().length;
    pad.emit("pointerdown", p(1, 100, 100)); pad.emit("pointerdown", p(2, 200, 100));
    pad.emit("pointermove", p(1, 100, 110)); pad.emit("pointermove", p(2, 200, 110)); h.frame();
    pad.emit("pointermove", p(1, 100, 110.25)); pad.emit("pointermove", p(2, 200, 110.25)); h.frame();
    pad.emit("pointerup", p(1, 100, 110.25)); pad.emit("pointerup", p(2, 200, 110.25));
    assert.deepEqual(h.events().slice(beforeScroll).map(e => e.phase), ["began", "changed", "ended"]);
    assert.equal(h.events()[beforeScroll + 1].dy, 0.25);
  } finally { h.restore(); }
});

test("two-finger jitter stays in scrolling; capture loss ends scrolling", async () => {
  const h = await harness();
  try {
    const pad = h.get("trackpad");
    const p = (id, x, y) => ({ pointerId: id, pointerType: "touch", clientX: x, clientY: y });
    pad.emit("pointerdown", p(1, 100, 100)); pad.emit("pointerdown", p(2, 200, 100));
    pad.emit("pointermove", p(1, 100, 120)); pad.emit("pointermove", p(2, 200, 120)); h.frame();
    pad.emit("pointermove", p(1, 90, 130)); h.frame();
    pad.emit("lostpointercapture", { pointerId: 1 });
    assert.ok(h.events().every(e => e.type === "scroll"));
    assert.equal(h.events().at(-1).phase, "ended");
  } finally { h.restore(); }
});

function flick(h, pause = 0, cancelled = false) {
  const pad = h.get("trackpad");
  const p = (id, y) => ({ pointerId: id, pointerType: "touch", clientX: id * 100, clientY: y });
  pad.emit("pointerdown", p(1, 100)); pad.emit("pointerdown", p(2, 100));
  pad.emit("pointermove", p(1, 120)); pad.emit("pointermove", p(2, 120)); h.frame();
  pad.emit("pointermove", p(1, 140)); pad.emit("pointermove", p(2, 140)); h.frame();
  h.advance(pause);
  pad.emit(cancelled ? "pointercancel" : "pointerup", p(1, 140));
  pad.emit("pointerup", p(2, 140));
}

test("flick glides after release with decreasing deltas and ends naturally", async () => {
  const h = await harness();
  try {
    flick(h);
    assert.equal(h.events().at(-1).phase, "ended");
    for (let i = 0; h.frameCount && i < 150; i++) h.frame();
    const glide = h.events().filter(e => e.phase?.startsWith("momentum_"));
    assert.equal(glide[0].phase, "momentum_began");
    assert.equal(glide.at(-1).phase, "momentum_ended");
    assert.ok(glide.length > 10);
    for (let i = 1; i < glide.length; i++) assert.ok(glide[i].dy < glide[i - 1].dy);
    assert.equal(h.frameCount, 0);
  } finally { h.restore(); }
});

test("a fast flick travels farther and keeps long-frame events within the server limit", async () => {
  const h = await harness();
  try {
    const swipe = swipeTouches(h, 2);
    swipe.move(0, -60);
    swipe.move(0, -120);
    swipe.lift(0, -120);
    assert.deepEqual(h.events().map(event => event.dy), [-60, -60, 0]);

    h.frame(48);
    const firstFrame = h.events().slice(3);
    assert.deepEqual(firstFrame.map(event => event.phase), ["momentum_began", "momentum_changed", "momentum_changed"]);
    assert.ok(firstFrame.reduce((distance, event) => distance - event.dy, 0) > 500);

    for (let i = 0; h.frameCount && i < 150; i++) h.frame();
    const glide = h.events().slice(3);
    assert.ok(glide.every(event => event.dy >= -200 && event.dy <= 0 && event.dx === 0));
    assert.ok(glide.reduce((distance, event) => distance - event.dy, 0) > 3000);
    assert.equal(glide.at(-1).phase, "momentum_ended");
    assert.equal(h.frameCount, 0);
  } finally { h.restore(); }
});

test("resting before release and cancelled touches do not launch momentum", async () => {
  for (const [pause, cancelled] of [[100, false], [0, true]]) {
    const h = await harness();
    try {
      flick(h, pause, cancelled); h.frame();
      assert.ok(h.events().every(e => !e.phase?.startsWith("momentum_")));
      assert.equal(h.frameCount, 0);
    } finally { h.restore(); }
  }
});

test("new touch stops momentum immediately without a residual frame", async () => {
  const h = await harness();
  try {
    flick(h); h.frame();
    assert.equal(h.events().at(-1).phase, "momentum_began");
    h.get("trackpad").emit("pointerdown", { pointerId: 3, pointerType: "touch", clientX: 100, clientY: 100 });
    assert.equal(h.events().at(-1).phase, "momentum_ended");
    const count = h.events().length;
    h.frame(); assert.equal(h.events().length, count);
  } finally { h.restore(); }
});

test("backgrounding or stalled frames cannot replay a momentum tail on reconnect", async () => {
  for (const hidden of [true, false]) {
    const h = await harness();
    try {
      flick(h); h.frame();
      if (hidden) { h.doc.hidden = true; h.doc.emit("visibilitychange"); }
      else h.frame(100);
      const count = h.events().length;
      h.frame(); assert.equal(h.events().length, count);
      assert.equal(h.frameCount, 0);
      if (hidden) {
        h.socket.drop(4008); h.doc.hidden = false; h.doc.emit("visibilitychange"); h.socket.open(); h.frame();
        assert.equal(h.events().length, 0);
      }
    } finally { h.restore(); }
  }
});

test("typing interrupts momentum before sending the edit", async () => {
  const h = await harness();
  try {
    flick(h); h.frame(); h.input("hello");
    assert.equal(h.events().at(-2).phase, "momentum_ended");
    assert.equal(h.events().at(-1).type, "edit");
    assert.equal(h.frameCount, 0);
  } finally { h.restore(); }
});

function swipeTouches(h, count) {
  const pad = h.get("trackpad");
  const point = (id, dx = 0, dy = 0) => ({ pointerId: id, pointerType: "touch", clientX: 30 + id * 55 + dx, clientY: 160 + dy });
  for (let id = 1; id <= count; id++) pad.emit("pointerdown", point(id));
  return {
    move(dx, dy, only = null) {
      for (let id = 1; id <= count; id++) if (only === null || id === only) pad.emit("pointermove", point(id, dx, dy));
      h.frame();
    },
    lift(dx, dy) { for (let id = 1; id <= count; id++) pad.emit("pointerup", point(id, dx, dy)); },
    cancel() { pad.emit("pointercancel", point(1)); },
  };
}

test("three-finger directions fire exactly once without scroll, click or momentum", async () => {
  for (const [dx, dy, action] of [[0, -70, "mission_control"], [0, 70, "app_expose"], [-70, 0, "next_space"], [70, 0, "previous_space"]]) {
    const h = await harness();
    try {
      h.input("previous focus");
      const swipe = swipeTouches(h, 3), before = h.events().length;
      swipe.move(dx, dy); swipe.move(dx * 2, dy * 2); swipe.lift(dx * 2, dy * 2); h.frame();
      assert.deepEqual(h.events().slice(before).map(e => [e.type, e.action]), [["gesture", action]]);
      assert.equal(h.get("typing").value, ANCHOR);
      assert.equal(h.frameCount, 0);
    } finally { h.restore(); }
  }
});

test("three-finger jitter, diagonal, isolated finger, timeout, cancellation and four fingers do not act", async () => {
  for (const scenario of ["jitter", "diagonal", "isolated", "timeout", "cancelled", "four"]) {
    const h = await harness();
    try {
      const swipe = swipeTouches(h, scenario === "four" ? 4 : 3);
      if (scenario === "timeout") h.advance(1700);
      if (scenario === "cancelled") swipe.cancel();
      if (scenario === "jitter") swipe.move(10, 0);
      else if (scenario === "diagonal") swipe.move(70, 70);
      else swipe.move(200, 0, scenario === "isolated" ? 1 : null);
      assert.equal(h.events().length, 0);
    } finally { h.restore(); }
  }
});

test("Pages override: right swipes Back, left Forward, once per gesture", async () => {
  for (const [dx, action] of [[70, "back"], [-70, "forward"]]) {
    const h = await harness("pages");
    try {
      assert.equal(h.get("horizontal-gesture").value, "pages");
      const swipe = swipeTouches(h, 2);
      swipe.move(dx, 0); swipe.move(dx * 2, 0); swipe.lift(dx * 2, 0); h.frame();
      assert.deepEqual(h.events().map(e => [e.type, e.action]), [["gesture", action]]);
    } finally { h.restore(); }
  }
});

test("Pages mode preserves vertical momentum and locks direction against horizontal drift", async () => {
  const h = await harness("pages");
  try {
    const swipe = swipeTouches(h, 2);
    swipe.move(2, 20); swipe.move(80, 40); swipe.lift(80, 40); h.frame();
    assert.ok(h.events().some(e => e.phase === "momentum_began"));
    assert.ok(h.events().every(e => e.type === "scroll" && e.dx === 0));
  } finally { h.restore(); }
});

test("Scroll setting preserves horizontal momentum; changing to Pages stops glide and enables navigation", async () => {
  const h = await harness("scroll");
  try {
    const swipe = swipeTouches(h, 2);
    swipe.move(20, 0); swipe.move(40, 0); swipe.lift(40, 0); h.frame();
    assert.equal(h.events().at(-1).phase, "momentum_began");
    assert.ok(h.events().at(-1).dx > 0);
    h.get("horizontal-gesture").value = "pages"; h.get("horizontal-gesture").emit("change");
    assert.equal(h.events().at(-1).phase, "momentum_ended");
    assert.equal(h.frameCount, 0);
    const next = swipeTouches(h, 2); next.move(70, 0); next.lift(70, 0);
    assert.equal(h.events().at(-1).action, "back");
  } finally { h.restore(); }
});

test("unfinished swipe is discarded across background and reconnect", async () => {
  const h = await harness();
  try {
    const swipe = swipeTouches(h, 3); swipe.move(20, 0);
    h.doc.hidden = true; h.doc.emit("visibilitychange");
    h.socket.drop(4008); h.doc.hidden = false; h.doc.emit("visibilitychange"); h.socket.open();
    swipe.move(100, 0); swipe.lift(100, 0); h.frame();
    assert.equal(h.events().length, 0);
  } finally { h.restore(); }
});

function touch(id, x, y) { return { identifier: id, clientX: x, clientY: y }; }
test("Safari TouchEvent batches recognize every three-finger direction once and ignore matching PointerEvents", async () => {
  for (const [dx, dy, action] of [[0, -45, "mission_control"], [0, 45, "app_expose"], [-45, 0, "next_space"], [45, 0, "previous_space"]]) {
    const h = await harness("scroll", true);
    try {
      const pad = h.get("trackpad"), initial = [touch(0, 100, 150), touch(1, 160, 150), touch(2, 220, 150)];
      for (const t of initial) pad.emit("pointerdown", { pointerId: t.identifier, pointerType: "touch", ...t });
      assert.equal(pad.emit("touchstart", { changedTouches: initial, touches: initial }).defaultPrevented, true);
      assert.match(h.get("gesture-feedback").textContent, /Three fingers/);
      const moved = initial.map(t => touch(t.identifier, t.clientX + dx, t.clientY + dy));
      assert.equal(pad.emit("touchmove", { changedTouches: moved, touches: moved }).defaultPrevented, true);
      h.frame(); pad.emit("touchend", { changedTouches: moved, touches: [] }); h.frame();
      for (const t of moved) pad.emit("pointerup", { pointerId: t.identifier, pointerType: "touch", ...t });
      assert.deepEqual(h.events().map(e => [e.type, e.action]), [["gesture", action]]);
    } finally { h.restore(); }
  }
});

test("Safari final touch batch is evaluated before any finger is removed", async () => {
  const h = await harness("scroll", true);
  try {
    const pad = h.get("trackpad"), initial = [touch(0, 100, 150), touch(1, 160, 150), touch(2, 220, 150)];
    pad.emit("touchstart", { changedTouches: initial, touches: initial });
    const ended = initial.map(t => touch(t.identifier, t.clientX, 105));
    pad.emit("touchend", { changedTouches: ended, touches: [] });
    assert.equal(h.events().length, 1);
    assert.equal(h.events()[0].action, "mission_control");
  } finally { h.restore(); }
});

test("Safari touch scroll still produces momentum and touchcancel stops queued gestures", async () => {
  const h = await harness("scroll", true);
  try {
    const pad = h.get("trackpad"), a = [touch(0, 100, 100), touch(1, 180, 100)];
    pad.emit("touchstart", { changedTouches: a, touches: a });
    for (const y of [120, 140]) {
      const b = a.map(t => touch(t.identifier, t.clientX, y));
      pad.emit("touchmove", { changedTouches: b, touches: b }); h.frame();
    }
    const end = a.map(t => touch(t.identifier, t.clientX, 140));
    pad.emit("touchend", { changedTouches: end, touches: [] }); h.frame();
    assert.equal(h.events().at(-1).phase, "momentum_began");
    const three = [...a, touch(2, 240, 100)];
    pad.emit("touchstart", { changedTouches: three, touches: three });
    const move = three.map(t => touch(t.identifier, t.clientX, 50));
    pad.emit("touchmove", { changedTouches: move, touches: move });
    const sent = h.events().length;
    pad.emit("touchcancel"); h.frame();
    assert.equal(h.events().length, sent);
    assert.match(h.get("gesture-feedback").textContent, /iOS cancelled/);
    assert.equal(h.frameCount, 0);
  } finally { h.restore(); }
});

test("Mac window buttons use the same commands and show acknowledgement rather than assumed success", async () => {
  const h = await harness();
  try {
    for (const action of ["mission_control", "app_expose", "previous_space", "next_space"]) {
      h.get(`gesture-${action}`).emit("click");
      const event = h.events().at(-1);
      assert.equal(event.action, action);
      assert.match(h.get("gesture-feedback").textContent, /Sending:/);
      h.socket.emit("message", { data: JSON.stringify({ type: "ack", seq: event.seq }) });
      assert.match(h.get("gesture-feedback").textContent, /Mac accepted:/);
    }
  } finally { h.restore(); }
});

test("outdated running server is explained before gesture commands are sent", async () => {
  const h = await harness();
  try {
    h.socket.emit("message", { data: JSON.stringify({ type: "ready", epoch: "old", time: Date.now() }) });
    h.get("gesture-mission_control").emit("click");
    assert.equal(h.events().length, 0);
    assert.match(h.get("gesture-feedback").textContent, /Restart the Mac server/);
  } finally { h.restore(); }
});

test("three-touch start dismisses the phone keyboard and discards unfinished composition", async () => {
  const h = await harness("scroll", true);
  try {
    h.get("keyboard").emit("click");
    const field = h.get("typing");
    field.emit("compositionstart"); h.input("unfinished", { isComposing: true });
    const contacts = [touch(0, 100, 150), touch(1, 160, 150), touch(2, 220, 150)];
    h.get("trackpad").emit("touchstart", { changedTouches: contacts, touches: contacts });
    assert.equal(h.doc.activeElement, null);
    assert.equal(h.get("typing-row").hidden, true);
    assert.equal(field.value, ANCHOR);
    field.emit("compositionend"); h.input("unfinished", { inputType: "insertFromComposition" }); h.tasks();
    assert.equal(h.events().length, 0);
  } finally { h.restore(); }
});

test("a controller failure is explained instead of silently losing a gesture", async () => {
  const h = await harness();
  try {
    h.get("gesture-mission_control").emit("click");
    h.socket.drop(1011);
    assert.match(h.get("gesture-feedback").textContent, /Mac input failed/);
    assert.match(h.get("gesture-feedback").textContent, /Accessibility/);
  } finally { h.restore(); }
});

function tapPad(h) {
  const p = { pointerId: 1, pointerType: "touch", clientX: 100, clientY: 100 };
  h.get("trackpad").emit("pointerdown", p); h.get("trackpad").emit("pointerup", p);
}
test("double and triple taps send increasing click counts without replaying earlier clicks", async () => {
  const h = await harness();
  try {
    for (let i = 0; i < 3; i++) { tapPad(h); h.advance(80); }
    assert.deepEqual(h.events().map(e => [e.type, e.count]), [["click", 1], ["click", 2], ["click", 3]]);
    h.advance(450); tapPad(h);
    assert.equal(h.events().at(-1).count, 1);
  } finally { h.restore(); }
});

test("Safari single-touch tap batches produce native double and triple click counts", async () => {
  const h = await harness("scroll", true);
  try {
    const pad = h.get("trackpad"), contact = touch(0, 150, 150);
    for (let i = 0; i < 3; i++) {
      pad.emit("touchstart", { changedTouches: [contact], touches: [contact] });
      pad.emit("touchend", { changedTouches: [contact], touches: [] });
      h.advance(80);
    }
    assert.deepEqual(h.events().map(e => e.count), [1, 2, 3]);
  } finally { h.restore(); }
});

test("cursor movement and right click reset the multi-tap sequence", async () => {
  const h = await harness();
  try {
    tapPad(h);
    const p = { pointerId: 1, pointerType: "touch", clientX: 100, clientY: 100 };
    const moved = { ...p, clientX: 120 };
    h.get("trackpad").emit("pointerdown", p); h.get("trackpad").emit("pointermove", moved); h.frame();
    h.get("trackpad").emit("pointerup", moved); tapPad(h);
    assert.equal(h.events().at(-1).count, 1);
    h.get("click-right").emit("click"); tapPad(h);
    assert.equal(h.events().at(-1).count, 1);
  } finally { h.restore(); }
});

test("holding Left click while another finger moves sends down, move, up for either release order", async () => {
  for (const releaseButtonFirst of [true, false]) {
    const h = await harness("scroll", true);
    try {
      const button = h.get("click-left"), pad = h.get("trackpad");
      const hold = { pointerId: 99, pointerType: "touch" };
      button.emit("pointerdown", hold);
      assert.equal(button.attributes.get("aria-pressed"), "true");
      const start = touch(0, 100, 100), moved = touch(0, 120, 100);
      pad.emit("touchstart", { changedTouches: [start], touches: [start] });
      pad.emit("touchmove", { changedTouches: [moved], touches: [moved, touch(5, 20, 20)] }); h.frame();
      if (releaseButtonFirst) button.emit("pointerup", hold);
      pad.emit("touchend", { changedTouches: [moved], touches: [] });
      if (!releaseButtonFirst) button.emit("pointerup", hold);
      button.emit("click", { detail: 1 }); // browser compatibility click
      assert.deepEqual(h.events().map(e => [e.type, e.state]), [["button", "down"], ["move", undefined], ["button", "up"]]);
      assert.equal(h.events()[1].dx, 30);
      assert.equal(button.attributes.get("aria-pressed"), "false");
      assert.equal(button.classes.has("held"), false);
    } finally { h.restore(); }
  }
});

test("cancel or lost capture releases a held button exactly once", async () => {
  for (const type of ["pointercancel", "lostpointercapture"]) {
    const h = await harness();
    try {
      const button = h.get("click-left"), hold = { pointerId: 99, pointerType: "touch" };
      button.emit("pointerdown", hold); button.emit(type, hold); button.emit("pointerup", hold);
      assert.deepEqual(h.events().map(e => e.state), ["down", "up"]);
      assert.equal(button.attributes.get("aria-pressed"), "false");
    } finally { h.restore(); }
  }
});

test("disconnect clears drag state and never replays a mouse-down after reconnect", async () => {
  const h = await harness();
  try {
    h.get("click-left").emit("pointerdown", { pointerId: 99, pointerType: "touch" });
    h.doc.hidden = true; h.doc.emit("visibilitychange");
    assert.equal(h.get("click-left").attributes.get("aria-pressed"), "false");
    h.socket.drop(4008); h.doc.hidden = false; h.doc.emit("visibilitychange"); h.socket.open(); h.frame();
    assert.equal(h.events().length, 0);
    tapPad(h); assert.equal(h.events()[0].type, "click");
  } finally { h.restore(); }
});

test("multi-finger gestures are suppressed during a held-button drag", async () => {
  const h = await harness();
  try {
    const hold = { pointerId: 99, pointerType: "touch" };
    h.get("click-left").emit("pointerdown", hold);
    const swipe = swipeTouches(h, 3); swipe.move(0, -80); swipe.lift(0, -80);
    h.get("click-left").emit("pointerup", hold);
    assert.deepEqual(h.events().map(e => e.type), ["button", "button"]);
  } finally { h.restore(); }
});

test("typing releases a held button before the edit and ignores the later physical release", async () => {
  const h = await harness();
  try {
    const hold = { pointerId: 99, pointerType: "touch" };
    h.get("click-left").emit("pointerdown", hold); h.input("hello");
    h.get("click-left").emit("pointerup", hold);
    assert.deepEqual(h.events().map(e => [e.type, e.state]), [["button", "down"], ["button", "up"], ["edit", undefined]]);
  } finally { h.restore(); }
});

test("old servers get a restart explanation for holds; assistive activation still clicks", async () => {
  const h = await harness();
  try {
    h.get("click-left").emit("click", { detail: 0 }); assert.equal(h.events()[0].type, "click");
    const count = h.events().length;
    h.socket.emit("message", { data: JSON.stringify({ type: "ready", protocol: 2, epoch: "old", time: Date.now() }) });
    h.get("click-left").emit("pointerdown", { pointerId: 99, pointerType: "touch" });
    assert.equal(h.events().length, count);
    assert.match(h.get("gesture-feedback").textContent, /Restart the Mac server/);
    tapPad(h); assert.equal(h.events().at(-1).count, undefined);
  } finally { h.restore(); }
});

test("QR fragment is removed before auto-pairing, with leading-zero codes preserved", async () => {
  const h = await harness("scroll", false, { hash: "#pair=012345" });
  try {
    assert.deepEqual(h.historyChanges, ["/"]);
    assert.deepEqual(h.pairRequests, [{ url: "/pair", code: "012345", historyCleared: true }]);
    assert.equal(h.socket.sent[0].type, "auth");
    assert.equal(h.socket.sent[0].token, "qr-test-token");
    assert.equal(h.preferences.get("recline-token"), "qr-test-token");
    assert.equal(h.get("pairing").hidden, true);
    assert.equal(h.get("code").value, "");
    assert.equal(h.events().length, 0);
  } finally { h.restore(); }
});

test("invalid or ambiguous QR fragments are removed without making an auth request", async () => {
  for (const hash of ["#pair=bad", "#pair=12345", "#pair=1234567", "#pair=123456&pair=654321"]) {
    const h = await harness("scroll", false, { hash });
    try {
      assert.equal(h.historyChanges.length, 1);
      assert.equal(h.pairRequests.length, 0);
      assert.equal(h.FakeSocket.instances.length, 0);
      assert.match(h.get("pair-error").textContent, /Invalid QR code/);
    } finally { h.restore(); }
  }
});

test("expired QR and already-connected phone errors do not retry or replay input", async () => {
  for (const failure of [401, 409]) {
    const h = await harness("scroll", false, { hash: "#pair=123456", failure });
    try {
      assert.equal(h.pairRequests.length, 1);
      assert.equal(h.FakeSocket.instances.length, 0);
      assert.equal(h.get("pairing").hidden, false);
      assert.equal(h.get("pair-button").disabled, false);
      assert.match(h.get("pair-error").textContent, failure === 401 ? /expired/ : /A phone is still connected/);
    } finally { h.restore(); }
  }
});


test("HTTPS QR pairing uses WSS and reconnects without downgrading", async () => {
  const h = await harness("scroll", false, { protocol: "https:", hash: "#pair=012345" });
  try {
    assert.equal(h.socket.url, "wss://127.0.0.1:8765/ws");
    assert.deepEqual(h.pairRequests, [{ url: "/pair", code: "012345", historyCleared: true }]);
    h.doc.hidden = true; h.doc.emit("visibilitychange");
    h.socket.drop(4008); h.doc.hidden = false; h.doc.emit("visibilitychange"); h.socket.open();
    assert.equal(h.socket.url, "wss://127.0.0.1:8765/ws");
    assert.equal(h.events().length, 0);
  } finally { h.restore(); }
});


function pinch(h, touch = false) {
  const pad = h.get("trackpad");
  const p = (id,x,y=100) => ({ pointerId:id,pointerType:"touch",clientX:x,clientY:y });
  const t = (id,x,y=100) => ({ identifier:id,clientX:x,clientY:y });
  if(touch) pad.emit("touchstart",{touches:[t(1,100),t(2,200)],changedTouches:[t(1,100),t(2,200)]});
  else { pad.emit("pointerdown",p(1,100)); pad.emit("pointerdown",p(2,200)); }
  return {
    move(a,b,y=100) {
      if(touch) pad.emit("touchmove",{touches:[t(1,a,y),t(2,b,y)],changedTouches:[t(1,a,y),t(2,b,y)]});
      else { pad.emit("pointermove",p(1,a,y)); pad.emit("pointermove",p(2,b,y)); }
      h.frame();
    },
    end(a,b) {
      if(touch) pad.emit("touchend",{touches:[],changedTouches:[t(1,a),t(2,b)]});
      else { pad.emit("pointerup",p(1,a)); pad.emit("pointerup",p(2,b)); }
      h.frame();
    },
    cancel() { if(touch) pad.emit("touchcancel"); else pad.emit("pointercancel",p(1,80)); }
  };
}

test("Safari pinch coalesces the touch batch and never emits a scroll, click or momentum",async()=>{
  const h=await harness("pages",true);
  try {
    const gesture=pinch(h,true);
    gesture.move(85,215); gesture.move(80,220); gesture.end(80,220);
    assert.deepEqual(h.events().map(e=>e.type),["magnify","magnify","magnify","magnify"]);
    assert.deepEqual(h.events().map(e=>e.phase),["began","changed","changed","ended"]);
    assert.ok(h.events().every(e=>Math.abs(e.delta)<=.25));
    assert.equal(h.frameCount,0);
    for(const type of ["gesturestart","gesturechange","gestureend"]) assert.equal(h.get("trackpad").emit(type).defaultPrevented,true);
  } finally {h.restore();}
});

test("two-finger gesture mode stays locked and an asymmetric pinch can zoom",async()=>{
  for(const mode of ["scroll","pages"]) {
    const h=await harness(mode);
    try {
      const gesture=pinch(h);
      gesture.move(100,230); // One moving finger: 30px separation vs 15px center movement.
      gesture.move(105,235,120); gesture.end(105,235);
      assert.ok(h.events().every(e=>e.type==="magnify"));
      assert.equal(h.events().at(-1).phase,"ended");
    } finally {h.restore();}
  }
});

test("cancel, typing, a third touch and lost capture finish a pinch without later replay",async()=>{
  for(const stop of ["cancel","typing","third","capture","keyboard"]) {
    const h=await harness();
    try {
      const gesture=pinch(h); gesture.move(85,215);
      if(stop==="cancel") gesture.cancel();
      if(stop==="typing") h.input("hello");
      if(stop==="third") h.get("trackpad").emit("pointerdown",{pointerId:3,pointerType:"touch",clientX:250,clientY:100});
      if(stop==="capture") h.get("trackpad").emit("lostpointercapture",{pointerId:1,pointerType:"touch"});
      if(stop==="keyboard") h.get("keyboard").emit("click");
      assert.equal(h.events().filter(e=>e.type==="magnify").at(-1).phase,"cancelled");
      const before=h.events().filter(e=>e.type==="magnify").length;
      gesture.move(60,240); gesture.end(60,240);
      assert.equal(h.events().filter(e=>e.type==="magnify").length,before);
    } finally {h.restore();}
  }
});

test("old servers explain pinch support without receiving unsupported input",async()=>{
  const h=await harness();
  try {
    h.socket.emit("message",{data:JSON.stringify({type:"ready",protocol:3,epoch:"old",time:Date.now()})});
    const gesture=pinch(h); gesture.move(85,215); gesture.end(85,215);
    assert.equal(h.events().length,0);
    assert.match(h.get("gesture-feedback").textContent,/restart Recline/);
  } finally {h.restore();}
});

test("pinch state is discarded across disconnect and backgrounding",async()=>{
  const h=await harness("scroll",true);
  try {
    const gesture=pinch(h,true); gesture.move(85,215);
    h.doc.hidden=true; h.doc.emit("visibilitychange");
    h.socket.drop(4008); h.doc.hidden=false; h.doc.emit("visibilitychange"); h.socket.open();
    gesture.move(50,250); gesture.end(50,250);
    assert.equal(h.events().length,0);
  } finally {h.restore();}
});

const singlePoint = (x, y) => ({ pointerId: 1, pointerType: "touch", clientX: x, clientY: y });
function singleFlick(h) {
  const pad = h.get("trackpad");
  pad.emit("pointerdown", singlePoint(100, 100));
  for (const [x, y] of [[120, 110], [140, 120]]) {
    pad.emit("pointermove", singlePoint(x, y)); h.frame();
  }
  pad.emit("pointerup", singlePoint(140, 120));
}

test("one-finger switch scrolls both axes even with two-finger Pages enabled, and restores cursor movement", async () => {
  const h = await harness("pages");
  try {
    const button = h.get("one-finger-scroll"), pad = h.get("trackpad");
    assert.equal(button.attributes.get("aria-checked"), "false");
    button.emit("click");
    assert.equal(button.attributes.get("aria-checked"), "true");
    for (const [dx, dy] of [[25, 0], [0, -25], [15, 20]]) {
      const before = h.events().length;
      pad.emit("pointerdown", singlePoint(100, 100));
      pad.emit("pointermove", singlePoint(100 + dx, 100 + dy)); h.frame();
      pad.emit("pointerup", singlePoint(100 + dx, 100 + dy));
      assert.deepEqual(h.events().slice(before).map(e => [e.type, e.dx, e.dy, e.phase]), [
        ["scroll", dx, dy, "began"], ["scroll", 0, 0, "ended"],
      ]);
    }
    button.emit("click");
    pad.emit("pointerdown", singlePoint(100, 100));
    pad.emit("pointermove", singlePoint(120, 110)); h.frame();
    pad.emit("pointerup", singlePoint(120, 110));
    assert.equal(h.events().at(-1).type, "move");
    assert.equal(h.events().at(-1).dx, 30);
    assert.equal(h.events().at(-1).dy, 15);
    assert.equal(button.attributes.get("aria-checked"), "false");
  } finally { h.restore(); }
});

test("one-finger scroll preserves taps and flushes Safari's final touch without duplicate pointer input", async () => {
  const h = await harness("pages", true, { oneFingerScroll: "true" });
  try {
    const pad = h.get("trackpad"), start = touch(1, 100, 100), jitter = touch(1, 103, 102);
    pad.emit("touchstart", { touches: [start], changedTouches: [start] });
    pad.emit("touchmove", { touches: [jitter], changedTouches: [jitter] }); h.frame();
    pad.emit("touchend", { touches: [], changedTouches: [jitter] });
    assert.deepEqual(h.events().map(e => [e.type, e.button]), [["click", "left"]]);
    const before = h.events().length, end = touch(1, 145, 120);
    pad.emit("pointerdown", singlePoint(100, 100));
    pad.emit("touchstart", { touches: [start], changedTouches: [start] });
    pad.emit("touchend", { touches: [], changedTouches: [end] });
    pad.emit("pointerup", singlePoint(145, 120)); h.frame();
    assert.deepEqual(h.events().slice(before).map(e => [e.type, e.phase, e.dx, e.dy]), [
      ["scroll", "began", 45, 20], ["scroll", "ended", 0, 0],
    ]);
  } finally { h.restore(); }
});

test("one-finger momentum runs on both axes and switching modes stops it", async () => {
  const h = await harness("pages", false, { oneFingerScroll: "true" });
  try {
    singleFlick(h); h.frame();
    const first = h.events().at(-1);
    assert.equal(first.phase, "momentum_began");
    assert.ok(first.dx > 0 && first.dy > 0);
    h.frame();
    assert.ok(h.events().at(-1).dx < first.dx && h.events().at(-1).dy < first.dy);
    h.get("one-finger-scroll").emit("click");
    assert.equal(h.events().at(-1).phase, "momentum_ended");
    const count = h.events().length; h.frame();
    assert.equal(h.events().length, count);
    assert.equal(h.frameCount, 0);
  } finally { h.restore(); }
});

test("mode changes, cancellation and reconnect discard unfinished one-finger scrolling", async () => {
  for (const action of ["switch", "pointercancel", "lostpointercapture", "background"]) {
    const h = await harness("pages", false, { oneFingerScroll: "true" });
    try {
      const pad = h.get("trackpad");
      pad.emit("pointerdown", singlePoint(100, 100));
      pad.emit("pointermove", singlePoint(120, 110)); h.frame();
      pad.emit("pointermove", singlePoint(140, 120));
      if (action === "switch") h.get("one-finger-scroll").emit("click");
      else if (action === "background") {
        h.doc.hidden = true; h.doc.emit("visibilitychange");
        h.socket.drop(4008); h.doc.hidden = false; h.doc.emit("visibilitychange"); h.socket.open();
      } else pad.emit(action, singlePoint(140, 120));
      const count = h.events().length;
      pad.emit("pointerup", singlePoint(140, 120)); h.frame();
      assert.equal(h.events().length, count);
      assert.equal(h.frameCount, 0);
      assert.ok(h.events().every(e => e.type === "scroll" && !e.phase.startsWith("momentum_")));
    } finally { h.restore(); }
  }
});

test("adding a second finger ends single scroll before pinch and never resumes scroll with the remaining finger", async () => {
  const h = await harness("pages", false, { oneFingerScroll: "true" });
  try {
    const pad = h.get("trackpad"), second = x => ({ ...singlePoint(x, 120), pointerId: 2 });
    pad.emit("pointerdown", singlePoint(100, 100));
    pad.emit("pointermove", singlePoint(100, 120)); h.frame();
    pad.emit("pointerdown", second(200));
    assert.deepEqual(h.events().map(e => e.phase), ["began", "ended"]);
    pad.emit("pointermove", singlePoint(80, 120)); pad.emit("pointermove", second(220)); h.frame();
    pad.emit("pointerup", second(220));
    const count = h.events().length;
    pad.emit("pointermove", singlePoint(50, 160)); h.frame();
    pad.emit("pointerup", singlePoint(50, 160)); h.frame();
    assert.equal(h.events().length, count);
    assert.deepEqual(h.events().map(e => [e.type, e.phase]), [
      ["scroll", "began"], ["scroll", "ended"],
      ["magnify", "began"], ["magnify", "changed"], ["magnify", "ended"],
    ]);
  } finally { h.restore(); }
});

test("holding Left click overrides one-finger scroll for dragging, including a hold started during a scroll", async () => {
  for (const midScroll of [false, true]) {
    const h = await harness("pages", false, { oneFingerScroll: "true" });
    try {
      const pad = h.get("trackpad"), button = h.get("click-left"), hold = { pointerId: 99, pointerType: "touch" };
      if (midScroll) {
        pad.emit("pointerdown", singlePoint(100, 100));
        pad.emit("pointermove", singlePoint(100, 120)); h.frame();
      }
      button.emit("pointerdown", hold);
      if (!midScroll) pad.emit("pointerdown", singlePoint(100, 120));
      pad.emit("pointermove", singlePoint(130, 130)); h.frame();
      pad.emit("pointerup", singlePoint(130, 130)); button.emit("pointerup", hold); h.frame();
      const expected = [["button", "down"], ["move", undefined], ["button", "up"]];
      if (midScroll) expected.unshift(["scroll", undefined], ["scroll", undefined]);
      assert.deepEqual(h.events().map(e => [e.type, e.state]), expected);
      assert.equal(h.frameCount, 0);
    } finally { h.restore(); }
  }
});

test("one-finger scroll preference is restored, saved and usable without local storage", async () => {
  let saved;
  let h = await harness();
  try {
    h.get("one-finger-scroll").emit("click");
    saved = h.preferences.get("recline-one-finger-scroll");
    assert.equal(saved, "true");
  } finally { h.restore(); }
  h = await harness("pages", false, { oneFingerScroll: saved });
  try {
    assert.equal(h.get("one-finger-scroll").attributes.get("aria-checked"), "true");
    assert.match(h.get("trackpad").attributes.get("aria-label"), /One finger to scroll/);
    h.get("one-finger-scroll").emit("click");
    assert.equal(h.preferences.get("recline-one-finger-scroll"), "false");
  } finally { h.restore(); }
  h = await harness("pages", false, { storageDenied: true });
  try {
    h.get("one-finger-scroll").emit("click"); singleFlick(h);
    assert.equal(h.get("one-finger-scroll").attributes.get("aria-checked"), "true");
    assert.ok(h.events().every(e => e.type === "scroll"));
  } finally { h.restore(); }
});

test("Automatic is the default and horizontal two-finger gestures route through the Mac, including momentum", async () => {
  const h = await harness(null);
  try {
    assert.equal(h.get("horizontal-gesture").value, "auto");
    const swipe = swipeTouches(h, 2);
    swipe.move(20, 0); swipe.move(40, 0); swipe.lift(40, 0); h.frame();
    assert.ok(h.events().every(e => e.type === "pan"));
    assert.deepEqual(h.events().map(e => e.phase), ["began", "changed", "ended", "momentum_began"]);
    h.get("trackpad").emit("pointerdown", singlePoint(100, 100)); h.frame();
    assert.equal(h.events().at(-1).phase, "momentum_ended");
    assert.equal(h.events().at(-1).type, "pan");
  } finally { h.restore(); }
});

test("Automatic keeps vertical scrolling locked despite horizontal drift and bypasses target detection", async () => {
  const h = await harness("auto");
  try {
    const swipe = swipeTouches(h, 2);
    swipe.move(2, 20); swipe.move(70, 40); swipe.lift(70, 40); h.frame();
    assert.ok(h.events().some(e => e.phase === "momentum_began"));
    assert.ok(h.events().every(e => e.type === "scroll" && e.dx === 0));
  } finally { h.restore(); }
});

test("Safari Automatic gestures send the final pan before lifting and pinch stays separate", async () => {
  const h = await harness("auto", true);
  try {
    const pad = h.get("trackpad"), a = [touch(1, 100, 100), touch(2, 200, 100)];
    pad.emit("touchstart", { touches: a, changedTouches: a });
    const b = a.map(t => touch(t.identifier, t.clientX + 60, t.clientY));
    pad.emit("touchend", { touches: [], changedTouches: b });
    assert.deepEqual(h.events().map(e => [e.type, e.phase]), [["pan", "began"], ["pan", "ended"]]);
    const before = h.events().length, zoom = pinch(h, true);
    zoom.move(75, 225); zoom.end(75, 225); h.frame();
    assert.ok(h.events().slice(before).every(e => e.type === "magnify"));
  } finally { h.restore(); }
});

test("Automatic mode changes and backgrounding end pan momentum without replay", async () => {
  for (const background of [true, false]) {
    const h = await harness("auto");
    try {
      const swipe = swipeTouches(h, 2);
      swipe.move(20, 0); swipe.move(40, 0); swipe.lift(40, 0); h.frame();
      assert.equal(h.events().at(-1).phase, "momentum_began");
      if (background) { h.doc.hidden = true; h.doc.emit("visibilitychange"); }
      else { h.get("horizontal-gesture").value = "scroll"; h.get("horizontal-gesture").emit("change"); }
      const count = h.events().length; h.frame();
      assert.equal(h.events().length, count);
      assert.equal(h.frameCount, 0);
      if (background) {
        h.socket.drop(4008); h.doc.hidden = false; h.doc.emit("visibilitychange"); h.socket.open(); h.frame();
        assert.equal(h.events().length, 0);
      } else assert.equal(h.events().at(-1).phase, "momentum_ended");
    } finally { h.restore(); }
  }
});

test("foreground keepalive is frequent enough to keep iPhone Wi-Fi awake", async () => {
  const h = await harness();
  try {
    assert.equal([...h.intervals.values()][0].delay, 100);
    const before = h.socket.sent.length;
    for (const { fn } of h.intervals.values()) fn();
    assert.equal(h.socket.sent.at(-1).type, "ping");
    assert.equal(h.socket.sent.length, before + 1);
  } finally { h.restore(); }
});

test("trackpad motion is sent immediately without waiting for an animation frame", async () => {
  const h = await harness();
  try {
    const pad = h.get("trackpad");
    const point = (x, y) => ({ pointerId: 1, pointerType: "touch", clientX: x, clientY: y });
    pad.emit("pointerdown", point(10, 10));
    pad.emit("pointermove", point(30, 10));
    assert.equal(h.events().at(-1).type, "move");
    assert.equal(h.events().at(-1).dx, 30);
    assert.equal(h.frameCount, 0);
    pad.emit("pointerup", point(30, 10));
  } finally { h.restore(); }
});

test("Safari touch batches send scroll immediately without waiting for an animation frame", async () => {
  const h = await harness("scroll", true);
  try {
    const pad = h.get("trackpad"), start = [touch(0, 100, 100), touch(1, 180, 100)];
    pad.emit("touchstart", { changedTouches: start, touches: start });
    const moved = start.map(t => touch(t.identifier, t.clientX, 130));
    pad.emit("touchmove", { changedTouches: moved, touches: moved });
    assert.equal(h.events().at(-1).type, "scroll");
    assert.equal(h.events().at(-1).dy, 30);
    assert.equal(h.frameCount, 0);
    pad.emit("touchend", { changedTouches: moved, touches: [] });
  } finally { h.restore(); }
});

test("Automatic falls back to scrolling on old servers and one-finger scrolling never routes to navigation", async () => {
  const h = await harness("auto", false, { oneFingerScroll: "true" });
  try {
    singleFlick(h); h.frame();
    assert.ok(h.events().every(e => e.type === "scroll"));
    h.socket.emit("message", { data: JSON.stringify({ type: "ready", protocol: 4, epoch: "old", time: Date.now() }) });
    const before = h.events().length, swipe = swipeTouches(h, 2);
    swipe.move(70, 0); swipe.lift(70, 0); h.frame();
    assert.match(h.get("gesture-feedback").textContent, /automatic scroll\/navigation/);
    assert.ok(h.events().slice(before).every(e => e.type === "scroll"));
  } finally { h.restore(); }
});

test("a remembered localStorage token reconnects without showing pairing", async () => {
  const h = await harness("scroll", false, { token: "remembered-token" });
  try {
    assert.equal(h.socket.sent[0].type, "auth");
    assert.equal(h.socket.sent[0].token, "remembered-token");
    assert.equal(h.get("pairing").hidden, true);
    assert.equal(h.preferences.get("recline-token"), "remembered-token");
  } finally { h.restore(); }
});

test("legacy sessionStorage tokens migrate into localStorage", async () => {
  const h = await harness("scroll", false, { token: null, legacySessionToken: "legacy-token" });
  try {
    assert.equal(h.socket.sent[0].token, "legacy-token");
    assert.equal(h.preferences.get("recline-token"), "legacy-token");
  } finally { h.restore(); }
});

test("forgetting pairing removes the persisted phone token", async () => {
  const h = await harness();
  try {
    h.get("forget").emit("click");
    assert.equal(h.preferences.has("recline-token"), false);
    assert.equal(h.socket.sent.at(-1).type, "unpair");
  } finally { h.restore(); }
});
