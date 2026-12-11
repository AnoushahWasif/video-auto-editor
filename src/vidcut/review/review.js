"use strict";

// The kept stretches of the source: the same rule as cutlist.segments() in Python, so the
// totals on the page are the ones render will use.
function segments(cuts, duration, minPiece) {
  const spans = cuts
    .filter((c) => c.action === "cut")
    .map((c) => [c.start, c.end])
    .sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const merged = [];
  for (const [start, end] of spans) {
    if (end - start < minPiece) continue;
    const last = merged[merged.length - 1];
    if (last && start - last[1] < minPiece) last[1] = Math.max(last[1], end);
    else merged.push([start, end]);
  }
  const keep = [];
  let at = 0;
  for (const [start, end] of merged) {
    if (start - at >= minPiece) keep.push([at, start]);
    at = end;
  }
  if (duration - at >= minPiece) keep.push([at, duration]);
  return keep;
}

function summary(cuts, duration, minPiece) {
  const keep = segments(cuts, duration, minPiece);
  const kept = keep.reduce((sum, [s, e]) => sum + (e - s), 0);
  return {
    kept,
    cut: duration - kept,
    joins: Math.max(keep.length - 1, 0),
    review: cuts.filter((c) => c.kind === "filler-review" && c.action === "keep").length,
  };
}

// Transcript words and cuts in time order. Python decides which cut each word is shown under
// (review.owners); a cut with no words (a silence, usually) gets a marker of its own.
function items(words, cuts) {
  const byId = new Map(cuts.map((c) => [c.id, c]));
  const out = words.map(([start, , text, id]) => ({
    gap: false,
    text,
    start,
    cut: (id && byId.get(id)) || null,
  }));
  const used = new Set(out.filter((w) => w.cut).map((w) => w.cut.id));
  const gaps = [...cuts]
    .sort((a, b) => a.start - b.start || a.end - b.end)
    .filter((c) => !used.has(c.id))
    .map((c) => ({ gap: true, start: c.start, cut: c }));
  // sort is stable, so a marker comes before a word that starts at the same time
  return [...gaps, ...out].sort((a, b) => a.start - b.start);
}

// The cut list as it should be saved: only each cut's action and the reviewed flag can change.
// Everything else (chapters, clips, anything a later format adds) is carried through as it came.
function exported(list, actions, reviewed) {
  return {
    ...list,
    reviewed,
    cuts: list.cuts.map((c) => ({ ...c, action: actions.get(c.id) })),
  };
}

// What to tell a person after saving. A browser never reveals where a file went, and a
// download usually lands in Downloads, where `vidcut render talk.mp4` won't look.
function savedMessage(name, downloaded, video, reviewed) {
  const where = downloaded ? `Downloaded ${name}, usually into your Downloads folder.` : `Saved ${name}.`;
  const next = reviewed
    ? `Render it with: vidcut render "${video}" "path/to/${name}"`
    : "It isn't marked reviewed yet, so render will refuse it.";
  return `${where} ${next}`;
}

function clock(seconds) {
  const m = Math.floor(seconds / 60);
  return `${String(m).padStart(2, "0")}:${(seconds - m * 60).toFixed(1).padStart(4, "0")}`;
}

function start(doc, win) {
  const data = JSON.parse(doc.getElementById("data").textContent);
  const list = data.cutlist;
  const duration = list.source.duration;
  const actions = new Map(list.cuts.map((c) => [c.id, c.action]));
  const marks = new Map(list.cuts.map((c) => [c.id, []]));
  const boxes = new Map();
  let reviewed = list.reviewed;
  let saved = true;

  const $ = (id) => doc.getElementById(id);
  const el = (tag, cls, text) => {
    const e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };

  doc.title = `Review: ${list.source.name}`;
  $("source").textContent = list.source.name;

  const transcript = $("transcript");
  for (const item of items(data.words, list.cuts)) {
    const text = item.gap ? `[${(item.cut.end - item.cut.start).toFixed(1)} s ${item.cut.kind}]` : item.text;
    const span = el("span", item.gap ? "gap" : "word", text);
    if (item.cut) {
      span.classList.add("in-cut", item.cut.kind);
      span.dataset.cut = item.cut.id;
      span.title = `${clock(item.cut.start)}-${clock(item.cut.end)}  ${item.cut.reason}`;
      marks.get(item.cut.id).push(span);
    }
    transcript.append(span, " ");
  }
  if (!data.words.length) transcript.append(el("p", "hint", "No transcript words for this file."));

  const rows = $("cuts");
  for (const c of list.cuts) {
    const row = el("li", `row ${c.kind}`);
    const label = el("label");
    const box = el("input");
    box.type = "checkbox";
    box.dataset.cut = c.id;
    boxes.set(c.id, box);
    label.append(box, el("span", "time", `${clock(c.start)}-${clock(c.end)}`), el("span", "kind", c.kind));
    row.append(label, el("span", "reason", c.reason));
    marks.get(c.id).push(row);
    rows.append(row);
  }

  function paint(id) {
    const on = actions.get(id) === "cut";
    for (const m of marks.get(id)) m.classList.toggle("kept", !on);
    boxes.get(id).checked = on;
  }

  function totals() {
    const now = list.cuts.map((c) => ({ ...c, action: actions.get(c.id) }));
    const s = summary(now, duration, data.min_piece);
    $("summary").textContent =
      `Keeps ${clock(s.kept)} of ${clock(duration)} (${clock(s.cut)} cut, ${s.joins} joins). ` +
      `${s.review} filler(s) marked for review are still kept.`;
  }

  function change() {
    saved = false;
    $("status").textContent = "Not saved yet.";
    totals();
  }

  function toggle(id) {
    actions.set(id, actions.get(id) === "cut" ? "keep" : "cut");
    paint(id);
    change();
  }

  for (const c of list.cuts) paint(c.id);
  totals();
  $("reviewed").checked = reviewed;

  transcript.addEventListener("click", (e) => {
    const id = e.target.dataset && e.target.dataset.cut;
    if (id) toggle(id);
  });
  rows.addEventListener("change", (e) => {
    const id = e.target.dataset && e.target.dataset.cut;
    if (id) toggle(id);
  });
  $("reviewed").addEventListener("change", (e) => {
    reviewed = e.target.checked;
    change();
  });

  function download(text) {
    const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
    const a = el("a");
    a.href = url;
    a.download = data.save_as;
    doc.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  $("save").addEventListener("click", async () => {
    const text = JSON.stringify(exported(list, actions, reviewed), null, 1) + "\n";
    let name = data.save_as;
    let downloaded = true;
    if (win.showSaveFilePicker) {
      try {
        const handle = await win.showSaveFilePicker({
          suggestedName: data.save_as,
          types: [{ description: "Cut list", accept: { "application/json": [".json"] } }],
        });
        const out = await handle.createWritable();
        await out.write(text);
        await out.close();
        name = handle.name;
        downloaded = false;
      } catch (e) {
        if (e.name === "AbortError") return;
        download(text);
      }
    } else {
      download(text);
    }
    saved = true;
    $("status").textContent = savedMessage(name, downloaded, list.source.name, reviewed);
  });

  win.addEventListener("beforeunload", (e) => {
    if (!saved) e.preventDefault();
  });
}

if (typeof module !== "undefined") {
  module.exports = { segments, summary, items, exported, clock, savedMessage };
} else {
  start(document, window);
}
