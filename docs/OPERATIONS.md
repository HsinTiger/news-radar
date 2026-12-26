# HsinTiger Social Automation operations

This is the current runbook for the canonical `HsinTiger/news-radar` system.
Historical documents that mention an orphan `state` branch are not operational
instructions. Runtime SQLite now lives in verified assets under the
`runtime-state-v1` GitHub Release.

## Truth hierarchy

1. Platform response and visible post/draft.
2. Canonical SQLite bundle with hash, `PRAGMA quick_check`, and readback.
3. D1 post/submission/metric record.
4. Workflow and collector logs.
5. AI or human narrative.

`pytest PASS`, workflow success, or a queue status does not prove a live post or
a Substack draft.

## Current safety state

```text
AUTOMATION_MODE=paused
SUBMISSION_PROCESSOR_MODE=paused
ENABLE_META_PUBLISH_NOW=false
SUBSTACK_AUTO_PUBLISH=false (invariant)
```

Keep these values until the corresponding owner canary passes. Engagement,
audience, knowledge sync, and draft-only composition may operate while Meta
publishing is paused.

## Owner surfaces

- Submission: <https://hsintiger.github.io/news-radar/substack-submit/>
- Dashboard: <https://hsintiger.github.io/news-radar/dashboard/>
- Worker health: <https://news-radar-submit.smartmmmoney.workers.dev/health>

The dashboard owner token belongs in browser `sessionStorage`, never source
code. Owner and service tokens are distinct.

## Daily checks

### GitHub Actions

```bash
gh run list --repo HsinTiger/news-radar --limit 20
gh workflow view engagement-monitor.yml --repo HsinTiger/news-radar
gh workflow view audience-monitor.yml --repo HsinTiger/news-radar
gh workflow view operational-sync.yml --repo HsinTiger/news-radar
gh workflow view learning-review.yml --repo HsinTiger/news-radar
```

Healthy means the latest expected run completed and its exact collector output
is credible. A scheduled workflow with no recent run is stale, not healthy.

### Scheduler dual-delivery contract

GitHub `schedule` is the primary trigger. The `news-radar-submit` Cloudflare
Worker is an independent watchdog and dispatches the same
`adaptive-scheduler.yml` ten minutes after each configured GitHub tick. It does
not compose or publish. Both paths share the `news-radar-production` concurrency
group, read canonical Release state, and must pass the same policy, platform
quota, time-window, and quality gates before `full_pipeline.yml` can run.

Keep `GITHUB_ACTIONS_TOKEN` as a Worker secret, never a `[vars]` value. Prefer a
fine-grained token limited to Actions write access for `HsinTiger/news-radar`.
The current delivery proof chain is:

```text
Cloudflare cron
-> D1 scheduler_watchdog_dispatch=healthy (GitHub API accepted + dispatch_id)
-> Actions event=workflow_dispatch, trigger_source=cloudflare_watchdog
-> D1 scheduler_watchdog_delivery=healthy (workflow started + matching dispatch_id)
-> schedule decision artifact
-> optional Full Cloud Pipeline run
-> platform post ID / API readback / canonical persistence
```

A Worker deploy, HTTP 204 from GitHub, or workflow heartbeat alone does not
prove a Meta post. If both GitHub and watchdog ticks arrive, the second decision
must report the already-met quota and must not dispatch another pipeline.

### Canonical runtime state

```bash
python scripts/state_store.py inspect --repo HsinTiger/news-radar
python scripts/state_store.py pull --repo HsinTiger/news-radar --root /tmp/news-radar-state-audit
```

The pull command verifies manifest identity, SHA-256, bundle structure,
SQLite `quick_check`, expected row counts, and full download readback. Never
replace Release assets manually.

Every writer must follow:

```text
lock -> pull -> mutate -> verify -> push -> download readback -> unlock
```

If the lease is held, wait or diagnose its producer. Do not bypass the lease.

### Social Ops D1

From `cloudflare-worker/`:

```bash
npx wrangler d1 migrations list hsintiger-social-ops --remote
npx wrangler d1 execute hsintiger-social-ops --remote --command \
  "SELECT platform,MAX(captured_at) latest,COUNT(*) samples FROM audience_snapshots GROUP BY platform;"
npx wrangler d1 execute hsintiger-social-ops --remote --command \
  "SELECT platform,metric,status,detail,captured_at FROM data_health_snapshots ORDER BY captured_at DESC LIMIT 20;"
npx wrangler d1 execute hsintiger-social-ops --remote --command \
  "SELECT platform,guard_version,evaluated,evidence_coverage,rewrite_count,block_count,legacy_excluded_count,captured_at FROM content_quality_snapshots ORDER BY captured_at DESC LIMIT 9;"
```

Follower health is owned by `audience-monitor.yml`. Engagement sync must not
write placeholder audience health rows.

## Metric contract

Platform metrics are not interchangeable:

| Platform | Current evidence | Dashboard / learning use |
|---|---|---|
| Facebook | `post_clicks`, reactions, comments | clicks and action score; impressions are not used |
| Instagram | views, reach, saves, likes, comments | native views/reach and actions |
| Threads | views, likes, replies, reposts, quotes | native views and actions |

Facebook `post_impressions` and `post_impressions_unique` are invalid for the
current account/API contract. `post_engaged_users` also failed the live canary.
Do not convert those failures into zero reach or healthy data. The initial
proposal score uses `likes + 2*comments + 3*shares + 0.25*clicks`; the click
coefficient is an assumption to recalibrate only after sufficient samples.

The engagement workflow runs hourly at minute 11. Bucket selection is
idempotent and accepts the nearest tick within ±45 minutes of post age 1h, 24h,
or 168h. A successful workflow with zero due buckets is healthy; a six-hour
schedule is not, because it silently misses most publish minutes.

Content-quality evidence is a separate signal. `block` fails closed. `rewrite`
gets one new-composition retry and, if unresolved, holds the new draft outside
the automatic queue. `warn` remains publishable but visible in the dashboard.
Historical backfill stores issue codes and a text hash only; it must report
`status_mutations=0` and must not rewrite old queue/status fields.

## Governed learning review

The weekly learning writer has no publishing credentials or publishing step.
Its required order is:

```text
Release lock -> verified pull -> remote lease assert
-> mirror D1 owner decisions -> apply exact approved topic/cadence actions
-> backfill quality evidence -> generate topic and per-platform cadence proposals
-> verified Release push -> D1 sync -> unlock
```

An approved proposal executes only when its JSONL and SQLite lineage identity
match, the current weight has not drifted, the values remain in `0.3..2.0`,
the absolute delta is at most `0.30`, and compare-and-swap plus readback pass.
A rejected proposal is mirrored but never executed. Stale operational sync
cannot downgrade `approved`, `rejected`, `applied`, or `superseded` status.

Cadence actions additionally require the same platform and exact current
cadence, both adjacent windows to retain their original sample/coverage/signal
evidence, a ratio that still crosses the proposal gate, a change of at most one
post/day, bounded slots/spacing, compare-and-swap, and readback. Until both
14-day windows reach 80% metric coverage, `insufficient_metric_coverage` is the
correct result and no frequency proposal should exist.

If any gate fails, keep the proposal in its current D1 state, preserve the
Release evidence, and inspect the `learning-review-<run_id>` artifact. Do not
edit `topic_weights` manually to make the workflow green.

## Deploy Worker and D1

Run deterministic gates first:

```bash
python -X utf8 -m pytest -q
python -m compileall -q src scripts
node --check cloudflare-worker/worker.js
node --check dashboard/app.js
npx wrangler deploy --dry-run --config cloudflare-worker/wrangler.toml
git diff --check
```

Apply D1 migrations before deploying Worker code that reads new columns:

```bash
cd cloudflare-worker
npx wrangler d1 migrations apply hsintiger-social-ops --remote
npx wrangler deploy
```

Then verify unauthenticated denial, authenticated dashboard read, CORS,
submission idempotency, `publish-now=409`, paused modes, and D1 readback. Never
print bearer tokens in logs.

## Pages deployment

`pages-deploy.yml` publishes these in-repo surfaces:

- `/substack-submit/`
- `/dashboard/`

After deployment, use an incognito browser or Playwright to verify page load,
token unlock, D1 data rendering, and the absence of console errors. A Pages
workflow success does not prove the Worker API is reachable from the browser.

## Mac workers

Installation and update commands live in
[`scripts/INSTALL_COMPOSE_LAUNCHAGENT.md`](../scripts/INSTALL_COMPOSE_LAUNCHAGENT.md).

Expected workers:

- `com.hsin.news-radar.compose`: hourly composition and full Substack drain.
- `com.hsin.news-radar.substack-fast`: immediate Substack drain every 5 minutes.

Both use `~/news_radar`, the Release-backed lease, and a local directory lock.
They do not read or push a `state` branch.

Enable them in two stages. Load `substack-fast` first and require
`mac_worker_doctor.py --require-remote-proof` after one immediate canary. Do not
load the hourly worker first when a backlog exists; that can create many drafts
before the cookie/API path has one current proof.

## Canary ladder

### Substack

1. Keep Meta paused.
2. Submit one small, non-sensitive source to Substack with immediate mode.
3. Confirm `source_queued` and the workflow URL.
4. Confirm Mac composition log and a real Substack draft.
5. Confirm local output via `substack_written_at`, then confirm remote evidence via
   `substack_draft_id` and `substack_drafted_at` in Release state.
6. Run operational sync and confirm D1 `draft_created`; local output alone must
   leave the submission at `source_queued`.

### Meta

1. Keep scheduled automation paused.
2. Compose three platform variants; publish Threads only.
3. Verify visible content, platform post ID, SQLite, D1, and first metrics.
4. Wait at least eight hours and review quality.
5. Canary Facebook and Instagram separately.
6. Only then consider `AUTOMATION_MODE=live` at bootstrap cadence.

## Incident response

Stop and keep evidence when any of these occurs:

- duplicate post or mismatched platform identity;
- Release hash/readback/SQLite failure;
- lease conflict that does not expire normally;
- auth failure or suspected credential exposure;
- invalid metric presented as healthy;
- Substack published instead of drafted;
- unexpected Meta post while paused.

Do not delete posts, Release assets, audit events, or local logs during triage.
Pause the relevant workflow/LaunchAgent, capture the run URL and timestamps,
then restore from the last verified Release asset if state corruption is proven.

## Substack：審題台、深度研究、每日 Note（2026-12-22）

**原則（主編 2026-12-22）**：不再把影片、訪談改寫成文章。每篇自己審題；影片只是發想起點，內容不進寫手。

| 排程（launchd） | 時間 | 做什麼 |
|---|---|---|
| `com.hsin.news-radar.essay-desk` | 21:10 | 備稿。發文前兩晚寫時事文：從 `week_pulse`（這一週跟荷包有關的台灣新聞、PTT／Google 搜尋、國外節目標題）挑一件事審題；其他晚上補一篇不會過期的後備。流程：審題 → 對過他說過的立場 → Deep Research → 回原網頁對帳 → **思辨桌** → 撰寫 → 順稿 → 畫圖 → 建草稿。週日順便補 Note 備用題庫 |
| 同上 | 10:40、14:10 | 發文日（週一、四）從備好的挑一篇，寫進 `.flagship.json`（`by=essay_desk`、`replaces_regular`）；沒有就當場補寫一篇 |
| `com.hsin.news-radar.daily-publish` | 17:00 | 寄出當天那篇（`publish_replacement`）。同一天絕不寄兩封 |
| `com.hsin.news-radar.daily-note` | 12:30 | Note 題目來源依序：短影音查證好的題目 → 每週題庫 → 新聞標題 |

- 粉專：審題台的文章發文當天 20:30 發一則（`fb_follow.queue_essay`，10:40 備稿、14:10 沒過再試一次）。用 `ESSAY_RULES`，不提節目；文章還沒上線或草稿被刪就不貼。
- 稿子寫好但圖不夠：存在狀態檔的 `briefs.<種類>.draft`，下一輪只重做圖。
- 開關（`.env`）：`ESSAY_DESK_LIVE=1` 才建草稿和排程；`ESSAYS_ONLY=1` 停掉節目改寫的例行文章（寫稿和發文都停）；`GEMINI_WEB_DRAFT=1` 正文先走網頁版、字數不到自動換 agy；`DAILY_NOTE_LIVE=1`。
- 主編不想發某一篇：在 Substack 刪掉那份草稿。程式會改發另一篇備好的，題目也不會再寫一次。
- 紀錄：`/tmp/news-radar-essay-desk.*.log`；狀態 `data/private/essay_desk.json`；研究包 `data/private/research_packs/`（都不進 git）。
- Deep Research 用專用 Chrome（埠 9339）。先試 Neon，不行改用氦，記在 `gemini_research_model.json`，一週後自動再試 Neon。每次都先關掉那次對話的「個人化智慧服務」，關不掉就不做。選單上的模型名字會中英文換來換去（12-26「氦」變成「Helium」），`gemini_web.SHOWN_AS` 兩種都認；再改名就補在那裡。跑太久會記下對話（`*.pending`），下一輪回去收報告。
- 對帳規則：數值要出現在它引用的那一頁，而且年份不能對不上；抓不到的網頁一律不採用。
- 測試不可以真的開研究：`research_pack.build` 在 pytest 裡會直接回 None。

### 思辨桌：先想通再動筆（2026-12-26）

主編 12-25 自己跟 Gemini 聊出〈當 AI 開始寫電路〉，反響是審題台的文章沒有過的。他不要每週靠自己給洞見，但要學那次「怎麼聊出來的」。拆開來看，差別不在資料：Gemini 第一版資料一樣，寫出來是分析師在講解；他頂回去兩次、換一個角度之後，才變成一個人在想事情。

`substack_radar/thinking_desk.py` 把那個過程放在研究和撰寫中間：
1. **起點是「哪裡怪」**：審題多了 `rumor`（外面怎麼講）和 `mismatch`（跟他說過的話哪裡對不上）。
2. **三問三答**：助手（Gemini 網頁版優先）照核對過的數據回答；替身（Claude 優先，不同家才不會附和）照他真正的問法追問：先反過來問 → 挑出像新聞稿的地方、丟出更根本的問題 → 提出自己的一把尺，拿去比具體的人。替身只能用經歷庫裡他說過的話。
3. **整理成一條路**：每一步都要有「一開始怎麼想 → 撞到什麼 → 改相信什麼」，加上兩三件還沒把握的事。跟他的立場相反就退回。
4. **寫手照他當時的指令寫**：貼整篇範本、講清楚是誰在想事情。第一版列了二十幾條規定，只寫得出一千二百字；拿掉之後寫到四千字。該守的線（編造經歷、數字、立場、照抄範本）都由程式在後面檢查。
5. **順稿**：最後一道照他第七輪的話，請它拿掉 AI 感。動到數字、變短、查出問題，就用順稿前的版本。

- 任何一步失敗都退回原本的寫法，不會開天窗。
- 私人檔案（不進 git）：他的提問和範本在 `data/private/style_samples/2026-12-25_ai_chip_dialogue/`；沒有這個資料夾也能跑，只是少了他的語氣。
- 每次寫兩篇挑一篇：一篇用網頁版分兩次寫（一次只肯寫一兩千字，怎麼要求都一樣），一篇用 agy 一次寫完。盲測前者最好讀、後者最有深度；分三次寫兩邊都沒比較好。
- 程式只擋 2,000 字以下和 7,000 字以上。上限太嚴會整篇作廢：試跑時模型連續五輪都縮不下來。正文數字最多 14 個，其他放圖。
- 盲測（2026-12-26，同題、同一批研究，五個模型各兩次、前後對調）：跟 12-24 已寄出的舊寫法比，「比較願意讀完」9 比 1，「看得到作者在想」「觀點沒看過」「像主編那篇的作者」都是 10 比 0。評審是 AI，不是讀者；準不準要看寄出後的讚、留言和分享。

### 標題、封面、圖卡、讀起來順不順（2026-12-26）

信哥：圖卡上「AI 改字零成本／誰敢簽字？」前後像是分開的、很 AI；同一篇的文章標題反而有人味。封面用一陣子了，要不要重新設計。

- **研究**：135 個中文電子報 5,916 篇標題（同一個頻道自己比）：兩截短句硬接、幾乎沒有虛詞的讚少約 9%（95% 區間少 3%–14%）；虛詞最多的四分之一讚多約 12%；有「你」或「我」多約 14%–18%；長短、問號、冒號、數字沒差。1,173 張封面：照片、插畫、圖表、印不印標題都沒有明顯差別。結論：標題要像講出來的一句話；封面換新是為了耐看，不要期待它帶來讚。
- **換行**（`line_break.py`）：封面和圖卡共用。用 macOS 內建斷詞，只在詞和詞之間、最好是標點後面換行；寧可字小一點也不切斷。`choppy()` 就是「兩張便條紙黏在一起」的檢查，標題和圖卡那句話都會過這關。
- **標題台**（`headline_desk.py`）：信哥本來就覺得標題還行，只補三件事：擋掉 `choppy()`、「你以為…其實…」這類每篇都能套的對比、提醒最近用過的句型。試過放寬到 26 字、多一種直述句、請另一個模型唸過再挑，寫出來更繞，盲比也沒有比較好，沒採用。
- **封面**（`cover_scene.py`，開關 `SCENE_COVER_LIVE=1`）：替身想五個畫面挑一個 → 網頁版 Gemini「建立圖像」照設定圖（`config/cover_ip/modelsheet_storybook_v2.png`）畫 → 查尺寸、圖上有沒有字、有沒有畫壞 → `cover.png`。最多試三個畫面，都不成就用角色＋標題的備用封面。用過的畫面記在 `data/private/cover_scenes.json`。備用封面的角色也換成同一套繪本版（`config/cover_ip/assets_storybook/`，14 個動作）；要換回黏土版，把 `character_cover.ASSETS_DIR` 改回 `assets`。
- **粉專圖卡**（`fb_cards.py`）：有新封面時第一張放畫、第二張上面一行小標題＋一句完整的話；沒有的話第一張放文章標題。數字留在句子裡，只標成紅色。
- **正文寫法沒有改**：試了三版「像坐在對面講給他聽」的指令，沒有一版比思辨桌原本的好。第一版把指令的用字抄進文章、段落黏成一大塊，讀完就淘汰；第二版比較像對話，但 AI 評審 19 次有 13 次說它更像 AI、願意讀完 8 比 11；第三版順不順 4 比 15、願意讀完 3 比 16。都會寫成「你可能會問…」「想像一下…」的公式。（舊的走過完整檢查、新的只有初稿加順稿，這個比法對舊的有利。）只多兩個防呆：固定開場白有次數上限（`TICS`）；最後順稿如果把段落黏在一起就用原本那版（試寫時 60 段被黏成 12 塊）。

### 投稿文章的來源行（2026-12-23）

文章開頭的「本篇根據」和文末的「主來源」，由 `compose._main_source` 決定：
- 投稿貼了網址：列那個網址。
- 只錄音、貼文字或給截圖：有附影片就列影片，有單獨一行的網頁連結就列網頁，什麼連結都沒有就不印。程式自己查到的資料只進「延伸研究」。
- 不列的：讀不到的網頁、雲端文件、AI 對話、內網、帶登入代碼的連結。連結裡「誰分享的」追蹤碼會拿掉。
- 投稿的標題不能直接給讀者看：可能是錄音檔的編號，也可能是主編寫給我們的話。編號和假網址另外擋在 `assert_reader_ready_markdown`，出現就不送進 Substack。

### 評估過、沒有接的：zh-tw-humanizer（2026-12-22）

`github.com/acchuang/zh-tw-humanizer`（MIT，看的是 commit `969a2550d843`，v2.0.0）。`scripts/check.py` 只用標準庫、不連網、不執行外部指令。
拿 73 篇文章正文（22.8 萬字）和 31 則 Note 實測，結論是**不接，只收了十個詞**：

| 看什麼 | 結果 |
|---|---|
| 硬規則：大陸用語 | 文章 233 個命中，至少 82% 是誤報：「數據」118、「用戶」45、「算法」28（22 個其實是正確的「演算法」，6 個是「計算方法」）。Note 0 個 |
| 硬規則：破折號、簡體字 | 我們本來就有閘門；簡體字多半是引用的影片原標題，不該改 |
| 句型提示（`--patterns`） | 一半以上是「不是…而是」，現有規則已限制一次 |
| 照它的提示退回改一次，再盲測 | 三個不同家的模型、前後順序對調：句型類**原稿 23 票、改稿 8 票**，愈改愈不順；「招聘→徵才」6 票全選改稿 |

所以有用的只有換用語，而這件事 `src/locale_tw.py` 用程式就能做，不必退稿、不花額度。這次做的事：
- 詞表補十個盲改不會錯的詞（招聘、編程、宕機、芯片、負載均衡…）。沒收的：數據、用戶、工資、網絡（人際網絡）、搜索（搜索隊）、回滾（來回滾動）、博主（賭博主要）。
- 審題台、每日 Note、投稿頁的 Note 接上同一張表（原本只有舊文章流程和 Meta 有接）。
- 修掉自己的錯：簡轉繁會把乾淨的繁體改壞（說明瞭、幹擾、獲準、拉昇），已有五篇帶著錯字發出去。現在沒有簡體字就一個字都不碰。

以後要重評：同一套做法在 `tests/unit/test_locale_tw.py` 有真實案例，先看新規則會不會動到乾淨的稿子，再看盲測。
