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

test("classifyMaterial handles YouTube variants, multiple links, and mixed text", () => {
  assert.deepEqual(classifyMaterial(""), { sourceType: "text", content: "" });
  assert.deepEqual(classifyMaterial(null), { sourceType: "text", content: "" });
  assert.deepEqual(classifyMaterial("http://example.com/x"), { sourceType: "url", content: "http://example.com/x" });
  assert.deepEqual(
    classifyMaterial("https://m.youtube.com/watch?v=1"),
    { sourceType: "youtube", content: "https://m.youtube.com/watch?v=1" },
  );
  assert.deepEqual(
    classifyMaterial("  HTTPS://YOUTUBE.COM/watch?v=a   https://youtu.be/b\t\nhttps://www.youtube.com/watch?v=c "),
    { sourceType: "youtube", content: "HTTPS://YOUTUBE.COM/watch?v=a,https://youtu.be/b,https://www.youtube.com/watch?v=c" },
  );
  assert.deepEqual(
    classifyMaterial("https://youtu.be/a https://example.com/b"),
    { sourceType: "text", content: "https://youtu.be/a https://example.com/b" },
  );
  assert.deepEqual(classifyMaterial("只有文字"), { sourceType: "text", content: "只有文字" });
});

test("destinationsToRoute deduplicates and keeps platform order", () => {
  assert.deepEqual(destinationsToRoute([]), { mode: "social_only", platforms: [] });
  assert.deepEqual(
    destinationsToRoute(["note", "fb", "note", "fb", "publish", "draft"]),
    { mode: "publish_now", platforms: ["facebook", "substack_note"] },
  );
});

test("validateOneStop checks errors in strict priority order and exact limits", () => {
  assert.equal(
    validateOneStop({ text: "", imageCount: 9, audioBytes: 99_999_999, destinations: [] }),
    "至少勾一個要發到哪裡。",
  );
  assert.equal(
    validateOneStop({ text: "", imageCount: 9, audioBytes: 99_999_999, destinations: ["draft", "publish"] }),
    "草稿和直發只能選一個。",
  );
  assert.equal(
    validateOneStop({ text: " \n ", imageCount: 0, audioBytes: 0, destinations: ["note"] }),
    "請提供網址、文字、截圖或錄音。",
  );
  assert.equal(
    validateOneStop({ text: "", imageCount: 6, audioBytes: 0, destinations: ["draft"] }),
    "",
  );
  assert.equal(
    validateOneStop({ text: "", imageCount: 7, audioBytes: 99_999_999, destinations: ["draft"] }),
    "截圖最多 6 張。",
  );
  assert.equal(
    validateOneStop({ text: "", imageCount: 0, audioBytes: 12 * 1024 * 1024, destinations: ["draft"] }),
    "",
  );
  assert.equal(
    validateOneStop({ text: "", imageCount: 0, audioBytes: 12 * 1024 * 1024 + 1, destinations: ["draft"] }),
    "錄音太大（上限 12 MB），請錄短一點。",
  );
});

test("buildOneStopPayload forces text when images or audio are attached", () => {
  const withImages = buildOneStopPayload({
    text: "  https://youtu.be/abc  ",
    angle: "",
    view: " 親身觀察 ",
    destinations: ["publish", "fb", "note"],
    images: [{ mime: "image/jpeg", data: "abc" }],
  });
  assert.deepEqual(withImages, {
    target: "substack",
    source_type: "text",
    content: "https://youtu.be/abc",
    note: "【角度】\n【我的想法】親身觀察",
    mode: "publish_now",
    platforms: ["facebook", "substack_note"],
    images: [{ mime: "image/jpeg", data: "abc" }],
  });

  const emptyImages = buildOneStopPayload({
    text: "https://example.com/a",
    angle: "角度",
    view: "",
    destinations: ["draft"],
    images: [],
  });
  assert.equal("images" in emptyImages, false);
  assert.equal("audio" in emptyImages, false);
  assert.equal(emptyImages.source_type, "url");
});

test("splitBase64 handles exact multiples and boundaries", () => {
  assert.deepEqual(splitBase64("abcdef", 3), ["abc", "def"]);
  assert.deepEqual(splitBase64("ab", 3), ["ab"]);
  assert.deepEqual(splitBase64(""), []);
});

test("audioMime accepts all supported Worker MIME types and normalises others", () => {
  const allowed = [
    "audio/mp4", "audio/x-m4a", "audio/m4a", "audio/aac",
    "audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav",
    "audio/webm", "audio/ogg",
  ];
  for (const mime of allowed) {
    assert.equal(audioMime(mime), mime);
    assert.equal(audioMime(`${mime.toUpperCase()}; codecs=opus`), mime);
  }
  assert.equal(audioMime("application/octet-stream"), "audio/mp4");
  assert.equal(audioMime(undefined), "audio/mp4");
});

test("destinationSummary covers Meta and all Substack modes in order", () => {
  assert.equal(destinationSummary({ target: "meta", platforms: ["facebook", "threads"] }), "Meta · facebook／threads");
  assert.equal(destinationSummary({ target: "meta", platforms: [] }), "Meta");
  assert.equal(destinationSummary({ target: "substack", requested_mode: "draft", platforms: ["facebook"] }), "草稿 · FB");
  assert.equal(destinationSummary({ target: "substack", requested_mode: "draft_variant", platforms: [] }), "草稿");
  assert.equal(
    destinationSummary({ target: "substack", requested_mode: "publish_now", platforms: ["facebook", "substack_note"] }),
    "Note · 直發 · FB",
  );
  assert.equal(
    destinationSummary({ target: "substack", requested_mode: "social_only", platforms: ["facebook", "substack_note"] }),
    "Note · FB",
  );
});

test("noteView handles every Note state", () => {
  assert.deepEqual(
    noteView({ platforms: ["substack_note"], note_post: { state: "approved", text: "內文", proposal_id: 3 } }),
    { label: "已按貼，幾分鐘內貼出", canDecide: false, text: "內文", url: null, proposalId: 3 },
  );
  assert.deepEqual(
    noteView({ platforms: ["substack_note"], note_post: { state: "posted", text: "內文", proposal_id: 3, url: "https://note" } }),
    { label: "Note 已貼出", canDecide: false, text: "內文", url: "https://note", proposalId: 3 },
  );
  assert.deepEqual(
    noteView({ platforms: ["substack_note"], note_post: { state: "skipped", text: "內文", proposal_id: 3 } }),
    { label: "這則 Note 不貼", canDecide: false, text: "內文", url: null, proposalId: 3 },
  );
  assert.deepEqual(
    noteView({ platforms: ["substack_note"], note_post: { state: "failed", text: "不該顯示", error: "逾時", proposal_id: 4 } }),
    { label: "Note 沒寫好：逾時", canDecide: false, text: "", url: null, proposalId: 4 },
  );
  assert.deepEqual(
    noteView({ platforms: ["substack_note"], note_post: { state: "post_failed", text: "內文", error: "403", proposal_id: 5 } }),
    { label: "貼文失敗：403", canDecide: true, text: "內文", url: null, proposalId: 5 },
  );
});

test("fbView handles every FB state with and without detail", () => {
  assert.deepEqual(fbView({ platforms: ["facebook"] }), { label: "FB 等文章寫好", url: null });
  assert.deepEqual(fbView({ platforms: ["facebook"], fb_post: { state: "queued" } }), { label: "FB 已排進發文時段", url: null });
  assert.deepEqual(
    fbView({ platforms: ["facebook"], fb_post: { state: "posted", url: "https://fb.com/1" } }),
    { label: "FB 已發", url: "https://fb.com/1" },
  );
  assert.deepEqual(fbView({ platforms: ["facebook"], fb_post: { state: "failed" } }), { label: "FB 沒發成", url: null });
  assert.deepEqual(
    fbView({ platforms: ["facebook"], fb_post: { state: "failed", detail: "權限不足" } }),
    { label: "FB 沒發成：權限不足", url: null },
  );
  assert.deepEqual(fbView({ platforms: ["facebook"], fb_post: { state: "skipped" } }), { label: "FB 這次不發", url: null });
  assert.deepEqual(
    fbView({ platforms: ["facebook"], fb_post: { state: "skipped", detail: "已發過" } }),
    { label: "FB 這次不發：已發過", url: null },
  );
});
