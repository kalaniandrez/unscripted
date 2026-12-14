/*! Unscripted core: matches what you say to your talking points.
    Runs in the browser (index.html) and in Node (the tests). No dependencies. MIT License. */
(function (root, make) {
  const api = make();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.Core = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  /** Lowercase, drop accents and punctuation, and pad with spaces so " word " only matches whole words. */
  function normalize(s) {
    return " " + String(s == null ? "" : s).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "")
      .replace(/[^\p{L}\p{N}]+/gu, " ").replace(/\s+/g, " ").trim() + " ";
  }

  /** True when a normalized alias is in a normalized text. A single word of 6 letters or more also matches
   *  by its stem (all but its last two letters, at least 5), so "transformed" also hears "transforming". */
  function sounds(alias, text) {
    if (text.includes(alias)) return true;
    const a = alias.trim();
    if (!a || a.includes(" ") || a.length < 6) return false;
    return text.includes(" " + a.slice(0, Math.max(5, a.length - 2)));
  }

  const clean = list => list.map(normalize).filter(a => a.trim().length > 1);

  /** A talk's points, ready to match. Each keeps its own fields and gets its matching state. */
  function prepare(points) {
    return (points || []).map((p, i) => {
      const groups = (p.keys || []).map(g => clean(Array.isArray(g) ? g : [g])).filter(g => g.length);
      return Object.assign({}, p, {
        i,
        group: p.group || "point",
        groups,
        phrases: clean(p.phrases || []),
        min: Math.min(p.min || 2, Math.max(1, groups.length)),
        state: "pending",   // pending | now | done
        first: null,        // seconds into the take when it was first hit
        last: null,         // the latest time it was heard
        upTo: -1,           // the newest sentence that already counted for it
      });
    });
  }

  /** What gets matched: the last two finished sentences plus the one in progress, each with its index and start time. */
  function pieces(finals, partial) {
    const last = finals.slice(-2);
    const out = last.map((f, k) => ({ i: finals.length - last.length + k, text: f.text, t: f.t }));
    if (partial && partial.text) out.push({ i: finals.length, text: partial.text, t: partial.t });
    return out;
  }

  /** The points those pieces cover, weakest first, so the strongest is applied last and ends up "now".
   *  A point only looks at sentences newer than the last one that counted for it: one sentence hits it once.
   *  It counts when one of its phrases is heard, or when words from at least `min` of its key groups are. */
  function score(points, list) {
    const wins = [];
    for (const p of points) {
      const fresh = list.filter(x => x.i > p.upTo);
      if (!fresh.length) continue;
      const text = normalize(fresh.map(x => x.text).join(" "));
      const phrase = p.phrases.some(a => sounds(a, text));
      const hits = p.groups.filter(g => g.some(a => sounds(a, text))).length;
      const lastPiece = fresh[fresh.length - 1];
      if (phrase || hits >= p.min) wins.push({ point: p, score: hits + (phrase ? 3 : 0), upTo: lastPiece.i, t: lastPiece.t });
    }
    return wins.sort((a, b) => a.score - b.score);
  }

  /** One take: what you said, which point is lit, and when you hit each one. */
  function createTake(talkPoints) {
    const take = {
      points: prepare(talkPoints),
      finals: [],     // [{t, t_end, time, text}] finished sentences, t in seconds into the take
      partial: null,  // {t, text} the sentence still being transcribed
      marks: [],      // [{after, i, t}] point i was hit at t; the mark goes right after final sentence `after` (-1 = first)
      now: null,      // index of the lit point
    };

    /** Light point i at time t. `sentence` is the index of the sentence that hit it: its mark goes just before that
     *  sentence (a click puts it at the end). Returns true the first time a point is hit by voice (worth a notice). */
    take.light = (i, t, byHand, sentence) => {
      const p = take.points[i];
      if (take.now != null && take.now !== i && take.points[take.now].state === "now") take.points[take.now].state = "done";
      const fresh = p.state === "pending";
      p.state = "now";
      take.now = i;
      if (p.first == null) p.first = t;
      p.last = t;
      if (fresh || byHand) take.marks.push({ after: sentence != null ? sentence - 1 : take.finals.length - 1, i, t });
      return fresh && !byHand;
    };

    /** A click or a number key: pending -> now -> done -> pending. */
    take.cycle = (i, t) => {
      const p = take.points[i];
      if (p.state === "pending") take.light(i, t, true);
      else if (p.state === "now") { p.state = "done"; if (take.now === i) take.now = null; }
      else {
        p.state = "pending"; p.first = null; p.last = null;
        if (take.now === i) take.now = null;
        take.marks = take.marks.filter(m => m.i !== i);
      }
    };

    /** Match what was said so far. A point is stamped with the start time of the sentence that hit it (what an editor
     *  needs), or with `now` when that time is unknown. Returns the points heard (hit) and those hit for the first time. */
    take.hear = now => {
      const hit = [], firsts = [];
      for (const w of score(take.points, pieces(take.finals, take.partial))) {
        const t = w.t != null ? w.t : now;
        w.point.upTo = w.upTo;
        hit.push(w.point.i);
        if (w.point.state === "now") { w.point.last = t; continue; }
        if (take.light(w.point.i, t, false, w.upTo)) firsts.push(w.point.i);
      }
      return { hit, firsts };
    };

    /** Start over with the same points. */
    take.reset = () => {
      take.finals = []; take.partial = null; take.marks = []; take.now = null;
      for (const p of take.points) { p.state = "pending"; p.first = null; p.last = null; p.upTo = -1; }
    };

    /** A short fingerprint of the points, to know whether a saved take still fits them. */
    take.signature = () => take.points.length + ":" + take.points.map(label).join("|");

    return take;
  }

  /** The short name of a point. */
  const label = p => p.label || p.text || "";

  /** m:ss */
  function clock(s) {
    s = Math.max(0, Math.floor(s || 0));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }

  /** The take as a plain-text transcript (points marked where you hit them) and as JSON for editing later. */
  function summarize(take, meta) {
    meta = meta || {};
    const lines = [`${meta.title || meta.talk || "Take"} · ${meta.when || new Date().toISOString()}`, ""];
    const marksAfter = k => take.marks.filter(m => m.after === k).map(m => `== ${label(take.points[m.i])} (${clock(m.t)}) ==`);
    lines.push(...marksAfter(-1));
    take.finals.forEach((f, k) => { lines.push(`[${clock(f.t)}] ${f.text}`, ...marksAfter(k)); });
    lines.push("", "Points:");
    for (const p of take.points) lines.push(`${p.state === "pending" ? "[ ]" : "[x]"} ${label(p)}${p.first != null ? " · " + clock(p.first) : ""}`);
    const json = {
      talk: meta.talk || null, title: meta.title || null, saved: meta.saved || new Date().toISOString(),
      engine: meta.engine || null, seconds: Math.round(meta.seconds || 0),
      sentences: take.finals,
      points: take.points.map(p => ({ i: p.i, group: p.group || "point", label: label(p), state: p.state, first: p.first, last: p.last })),
      marks: take.marks,
    };
    return { txt: lines.join("\n") + "\n", json };
  }

  return { normalize, sounds, prepare, pieces, score, createTake, label, clock, summarize };
});
