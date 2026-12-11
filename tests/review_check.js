// Runs the review page's functions on cases from test_review_js.py: JSON in on stdin, JSON out.
"use strict";

const page = require(process.argv[2]);

const cases = JSON.parse(require("fs").readFileSync(0, "utf8"));
const out = cases.map(({ list, words, minPiece, flip, reviewed }) => {
  const chapters = list.chapters || [];
  const actions = new Map(list.cuts.map((c) => [c.id, c.action]));
  const accepted = new Map([...chapters, ...(list.clips || [])].map((x) => [x.id, x.accepted]));
  for (const id of flip) {
    if (actions.has(id)) actions.set(id, actions.get(id) === "cut" ? "keep" : "cut");
    else accepted.set(id, !accepted.get(id));
  }
  const saved = page.exported(list, actions, reviewed, accepted);
  return {
    segments: page.segments(list.cuts, list.source.duration, minPiece),
    summary: page.summary(list.cuts, list.source.duration, minPiece),
    saved: JSON.stringify(saved, null, 1) + "\n",
    items: page.items(words, list.cuts, chapters).map((i) => [
      i.chapter ? "chapter" : i.gap ? "gap" : "word",
      i.chapter ? i.chapter.id : i.cut ? i.cut.id : null,
      i.start,
    ]),
  };
});
process.stdout.write(JSON.stringify(out));
