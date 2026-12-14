// Tests for the matching core and the talk files. Run: node --test tests/
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const Core = require("../core.js");

const ROOT = path.join(__dirname, "..");
const n = Core.normalize;
const say = (take, text, t) => { take.finals.push({ t, t_end: t, time: "", text }); take.partial = null; return take.hear(t); };
function loadTalk(file) {
  const ctx = { window: {} };
  vm.runInNewContext(fs.readFileSync(file, "utf8"), ctx);
  return ctx.window.TALK;
}

test("normalize lowercases, drops accents and punctuation, pads with spaces", () => {
  assert.equal(n("¡Qué día, Ñandú!"), " que dia nandu ");
  assert.equal(n("  It's DONE...  "), " it s done ");
  assert.equal(n("Привет, мир"), " привет мир ");
  assert.equal(n(null), "  ");
});

test("sounds matches whole words and phrases, and long words by their stem", () => {
  assert.ok(Core.sounds(n("ship"), n("we ship today")));
  assert.ok(!Core.sounds(n("ship"), n("relationship status")));
  assert.ok(Core.sounds(n("next week"), n("see you next week")));
  assert.ok(Core.sounds(n("transformed"), n("it is transforming fast")));
  assert.ok(!Core.sounds(n("broke"), n("brokenness")));
});

test("a point counts with min key groups, or with one phrase", () => {
  const [p] = Core.prepare([{ label: "Shipped", keys: [["shipped", "launched"], ["feature", "app"]] }]);
  assert.equal(p.group, "point");
  assert.equal(p.min, 2);
  assert.equal(Core.score([p], [{ i: 0, text: "I launched it" }]).length, 0);
  assert.equal(Core.score([p], [{ i: 0, text: "I launched the new app" }]).length, 1);
  const [q] = Core.prepare([{ text: "q", keys: [["one"]], phrases: ["magic words"] }]);
  assert.equal(q.min, 1);
  assert.equal(Core.score([q], [{ i: 0, text: "say the magic words" }]).length, 1);
  assert.equal(Core.score([q], [{ i: 0, text: "nothing here" }]).length, 0);
});

test("the strongest match ends up as the current point", () => {
  const points = Core.prepare([
    { label: "Weak", keys: [["alpha"]] },
    { label: "Strong", keys: [["alpha"]], phrases: ["alpha beta"] },
  ]);
  const wins = Core.score(points, [{ i: 0, text: "alpha beta" }]);
  assert.deepEqual(wins.map(w => w.point.label), ["Weak", "Strong"]);
});

test("the example talk: points light up as you say them, one at a time", () => {
  const talk = loadTalk(path.join(ROOT, "talks", "example.js"));
  const take = Core.createTake(talk.points);
  const byLabel = l => take.points.find(p => p.label === l);
  say(take, "Hey, here is what happened this week.", 1);
  assert.equal(take.points[0].state, "now");
  let r = say(take, "First, I shipped the new version of the app on Monday.", 5);
  assert.equal(byLabel("What I shipped").state, "now");
  assert.equal(take.points[0].state, "done");
  assert.deepEqual(r.firsts, [byLabel("What I shipped").i]);
  say(take, "Then the upload broke on Tuesday, and I fixed it with a workaround.", 12);
  assert.equal(byLabel("What broke").state, "now");
  assert.equal(byLabel("What I shipped").state, "done");
  r = say(take, "Anyway, moving on.", 15);
  assert.deepEqual(r.hit, []);
  assert.equal(byLabel("What broke").state, "now");
  assert.equal(take.points.filter(p => p.state === "now").length, 1);
  assert.equal(byLabel("What I shipped").first, 5);
  assert.equal(byLabel("A number").state, "pending");
});

test("one sentence counts once; saying a point again later brings it back", () => {
  const take = Core.createTake([{ label: "A", keys: [["alpha"]] }, { label: "B", keys: [["beta"]] }]);
  say(take, "alpha", 1);
  say(take, "beta", 2);
  assert.equal(take.points[0].state, "done");
  say(take, "something else", 3);
  assert.equal(take.points[0].state, "done");
  say(take, "back to alpha", 4);
  assert.equal(take.points[0].state, "now");
  assert.equal(take.points[0].first, 1);
  assert.equal(take.points[1].state, "done");
});

test("a point is stamped with when its sentence was said, and marked just before it", () => {
  const take = Core.createTake([{ label: "A", keys: [["alpha"]] }]);
  take.finals.push({ t: 1, text: "hello" }, { t: 4, text: "now alpha" });
  take.hear(9);   // heard late (a slow machine): the stamp is still 4, the sentence's start
  assert.equal(take.points[0].first, 4);
  assert.deepEqual(take.marks, [{ after: 0, i: 0, t: 4 }]);
});

test("a partial sentence can light a point before the sentence ends", () => {
  const take = Core.createTake([{ label: "A", keys: [["alpha"]] }]);
  take.partial = { t: 2, text: "so alpha" };
  const r = take.hear(2);
  assert.deepEqual(r.firsts, [0]);
  assert.equal(take.points[0].state, "now");
});

test("clicking a point cycles pending, now, done, pending", () => {
  const take = Core.createTake([{ label: "A", keys: [["alpha"]] }, { label: "B", keys: [["beta"]] }]);
  take.cycle(1, 3);
  assert.equal(take.points[1].state, "now");
  assert.equal(take.points[1].first, 3);
  assert.equal(take.marks.length, 1);
  take.cycle(1, 4);
  assert.equal(take.points[1].state, "done");
  assert.equal(take.now, null);
  take.cycle(1, 5);
  assert.equal(take.points[1].state, "pending");
  assert.equal(take.points[1].first, null);
  assert.equal(take.marks.length, 0);
});

test("reset starts a new take with the same points", () => {
  const take = Core.createTake([{ label: "A", keys: [["alpha"]] }]);
  say(take, "alpha", 1);
  const sig = take.signature();
  take.reset();
  assert.equal(take.finals.length, 0);
  assert.equal(take.points[0].state, "pending");
  assert.equal(take.points[0].upTo, -1);
  assert.equal(take.signature(), sig);
});

test("summarize writes a transcript with the points marked, and JSON", () => {
  const take = Core.createTake([{ label: "Alpha", keys: [["alpha"]] }, { label: "Beta", keys: [["beta"]] }]);
  say(take, "alpha first", 2);
  say(take, "then nothing", 65);
  const { txt, json } = Core.summarize(take, { talk: "t", title: "Test", when: "today", seconds: 70 });
  assert.match(txt, /^Test · today\n/);
  assert.match(txt, /\n== Alpha \(0:02\) ==\n\[0:02\] alpha first\n\[1:05\] then nothing\n/);
  assert.match(txt, /\[x\] Alpha · 0:02\n\[ \] Beta\n$/);
  assert.equal(json.points[0].state, "now");
  assert.equal(json.sentences.length, 2);
  assert.equal(json.seconds, 70);
});

test("every talk file is valid: each point has text, a known group, and words to hear", () => {
  const dir = path.join(ROOT, "talks");
  for (const f of fs.readdirSync(dir).filter(f => f.endsWith(".js"))) {
    const talk = loadTalk(path.join(dir, f));
    assert.ok(talk && Array.isArray(talk.points) && talk.points.length, `${f}: no points`);
    for (const p of talk.points) {
      assert.ok(p.text, `${f}: a point without text`);
      assert.ok(["open", "point", "takeaway", "close"].includes(p.group || "point"), `${f}: unknown group ${p.group}`);
      assert.ok((p.keys || []).length || (p.phrases || []).length, `${f}: "${p.text}" can never be heard`);
    }
  }
});

test("every element the page script looks up exists in the page", () => {
  const html = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
  const ids = new Set([...html.matchAll(/\sid="([^"]+)"/g)].map(m => m[1]));
  const used = new Set([...html.matchAll(/\$\("#([A-Za-z0-9_-]+)/g)].map(m => m[1]));
  assert.deepEqual([...used].filter(id => !ids.has(id)), []);
});
