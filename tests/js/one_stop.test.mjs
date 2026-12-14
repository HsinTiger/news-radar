// WO-11 驗收：一站式投稿的純函式（dashboard/ops-core.mjs）。這個檔是驗收標準，不准改。
import test from "node:test";
import assert from "node:assert/strict";

import {
  audioMime,
  buildOneStopPayload,
  classifyMaterial,
  destinationSummary,
  destinationsToRoute,
  fbView,
  noteView,
  splitBase64,
  validateOneStop,
} from "../../dashboard/ops-core.mjs";

test("classifyMaterial: one link, YouTube links, mixed text", () => {
  assert.deepEqual(classifyMaterial("   "), { sourceType: "text", content: "" });
  assert.deepEqual(classifyMaterial("https://example.com/a"), { sourceType: "url", content: "https://example.com/a" });
  assert.deepEqual(classifyMaterial("  https://youtu.be/abc  "), { sourceType: "youtube", content: "https://youtu.be/abc" });
  assert.deepEqual(
    classifyMaterial("https://www.youtube.com/watch?v=x\nhttps://youtu.be/y"),
    { sourceType: "youtube", content: "https://www.youtube.com/watch?v=x,https://youtu.be/y" },
  );
  assert.deepEqual(classifyMaterial("看這篇 https://example.com/a"), { sourceType: "text", content: "看這篇 https://example.com/a" });
  assert.deepEqual(
    classifyMaterial("https://example.com/a https://example.com/b"),
    { sourceType: "text", content: "https://example.com/a https://example.com/b" },
  );
});

test("destinationsToRoute maps checkboxes to mode and platforms", () => {
  assert.deepEqual(destinationsToRoute(["draft"]), { mode: "draft_priority", platforms: [] });
  assert.deepEqual(destinationsToRoute(["publish", "fb"]), { mode: "publish_now", platforms: ["facebook"] });
  assert.deepEqual(destinationsToRoute(["note"]), { mode: "social_only", platforms: ["substack_note"] });
  assert.deepEqual(destinationsToRoute(["note", "fb"]), { mode: "social_only", platforms: ["facebook", "substack_note"] });
  assert.deepEqual(destinationsToRoute(["draft", "note", "fb"]), { mode: "draft_priority", platforms: ["facebook", "substack_note"] });
});

test("validateOneStop explains what is missing", () => {
  const ok = { text: "素材", imageCount: 0, audioBytes: 0, destinations: ["draft"] };
  assert.equal(validateOneStop(ok), "");
  assert.equal(validateOneStop({ ...ok, destinations: [] }), "至少勾一個要發到哪裡。");
  assert.equal(validateOneStop({ ...ok, destinations: ["draft", "publish"] }), "草稿和直發只能選一個。");
  assert.equal(validateOneStop({ ...ok, text: "  " }), "請提供網址、文字、截圖或錄音。");
  assert.equal(validateOneStop({ ...ok, text: "", audioBytes: 1000 }), "");
  assert.equal(validateOneStop({ ...ok, imageCount: 7 }), "截圖最多 6 張。");
  assert.equal(validateOneStop({ ...ok, audioBytes: 13 * 1024 * 1024 }), "錄音太大（上限 12 MB），請錄短一點。");
});

test("buildOneStopPayload builds one Substack submission", () => {
  const payload = buildOneStopPayload({
    text: "https://youtu.be/abc", angle: " 角度 ", view: " 我的想法 ", destinations: ["note", "draft"],
  });
  assert.deepEqual(payload, {
    target: "substack", source_type: "youtube", content: "https://youtu.be/abc",
    note: "【角度】角度\n【我的想法】我的想法", mode: "draft_priority", platforms: ["substack_note"],
  });
  const withAudio = buildOneStopPayload({
    text: "https://example.com/a", angle: "切角", view: "", destinations: ["fb"],
    audio: { mime: "audio/mp4", chunks: 3, role: "view" },
  });
  assert.equal(withAudio.source_type, "text");
  assert.equal(withAudio.content, "https://example.com/a");
  assert.equal(withAudio.note, "切角");
  assert.deepEqual(withAudio.audio, { mime: "audio/mp4", chunks: 3, role: "view" });
  assert.equal(withAudio.mode, "social_only");
});

test("splitBase64 keeps every byte and respects the chunk size", () => {
  assert.deepEqual(splitBase64("", 3), []);
  assert.deepEqual(splitBase64("abcd", 3), ["abc", "d"]);
  const big = "A".repeat(2_000_001);
  const parts = splitBase64(big);
  assert.equal(parts.join(""), big);
  assert.ok(parts.every((p) => p.length <= 900_000));
});

test("history helpers describe destinations, Note and FB states", () => {
  assert.equal(destinationSummary({ target: "substack", requested_mode: "draft_priority", platforms: ["facebook", "substack_note"] }), "Note · 草稿 · FB");
  assert.equal(destinationSummary({ target: "substack", requested_mode: "publish_now", platforms: [] }), "直發");
  assert.equal(destinationSummary({ target: "substack", requested_mode: "social_only", platforms: ["substack_note"] }), "Note");
  assert.equal(noteView({ platforms: [] }), null);
  assert.deepEqual(noteView({ platforms: ["substack_note"] }), { label: "瑞瑞寫 Note 中", canDecide: false, text: "", url: null, proposalId: null });
  assert.deepEqual(
    noteView({ platforms: ["substack_note"], note_post: { state: "proposed", text: "全文", proposal_id: 7 } }),
    { label: "Note 等你按貼", canDecide: true, text: "全文", url: null, proposalId: 7 },
  );
  assert.equal(noteView({ platforms: ["substack_note"], note_post: { state: "posted", text: "全文", proposal_id: 7, url: "https://n" } }).url, "https://n");
  assert.equal(fbView({ platforms: [] }), null);
  assert.equal(fbView({ platforms: ["facebook"] }).label, "FB 等文章寫好");
  assert.equal(fbView({ platforms: ["facebook"], fb_post: { state: "queued" } }).label, "FB 已排進發文時段");
});

test("audioMime normalises what browsers report", () => {
  assert.equal(audioMime(""), "audio/mp4");
  assert.equal(audioMime("audio/webm;codecs=opus"), "audio/webm");
  assert.equal(audioMime("audio/x-m4a"), "audio/x-m4a");
  assert.equal(audioMime("video/mp4"), "audio/mp4");
});
