"""文章用的資料圖（2026-12-22 主編：「要給我更多圖表數據，目前的論述略顯單薄」）。

一份 spec 畫一張圖，數字由程式畫，不讓模型畫圖。多數人用手機收信，圖會縮到約 360px 寬，
所以字級很大、一張圖只講一件事：標題就是結論，數字直接標在圖上，圖腳寫來源和假設。

spec 共同欄位：type、title（結論）、unit（單位說明）、note（來源＋假設）
- bars   ：items=[{"label","value","hi"?}]，橫條；fmt 例 "{:,.0f} 萬"
- pairs  ：items=[{"label","a","b"}]，names=["基金","投資人"]，每組兩條，可有負數
- columns：x=[標籤], y=[值], marks=[{"i","text"}], ticks=[i...]；時間序列長條
- lines  ：x=[標籤], series=[{"name","y","hi"?}], ticks=[i...], marks 同上（掛在 hi 那條線）
"""
from __future__ import annotations

import re
from pathlib import Path

from src.cover_renderer import FONT_BRAND_PATH, FONT_TITLE_PATH

INK, SOFT, GRID, HI, LOW, BASE = "#16243A", "#55647A", "#E3E8EE", "#D9512C", "#1F5FBF", "#B9C4D0"
W, DPI = 1456, 100


def _wrap(text: str, width: int) -> str:
    """中文算 1 格、英數算半格的換行；英文單字和「1,931」這種數字不拆開，標點不放行首。"""
    lines, line, n = [], "", 0.0
    for tok in re.findall(r"\n|[A-Za-z0-9][A-Za-z0-9.,%/:+-]*|.", text):
        if tok == "\n":
            lines.append(line); line, n = "", 0.0
            continue
        w = sum(0.55 if ord(c) < 0x2E80 else 1.0 for c in tok)
        if n + w > width and line and tok not in "，。、；：？！）」》%":
            lines.append(line); line, n = "", 0.0
            tok = tok.lstrip()
        line, n = line + tok, n + w
    return "\n".join(x.rstrip() for x in [*lines, line]).strip("\n")


def check_spec(spec: dict) -> list[str]:
    """畫圖前先擋：缺欄位、數字數量對不上、沒寫來源。"""
    bad = [f"缺 {k}" for k in ("type", "title", "note") if not str(spec.get(k) or "").strip()]
    t = spec.get("type")
    if t not in ("bars", "pairs", "columns", "lines"):
        return bad + [f"不認識的圖：{t}"]
    if "來源" not in str(spec.get("note")) and "試算" not in str(spec.get("note")):
        bad.append("note 沒寫來源")
    if t in ("bars", "pairs"):
        items = spec.get("items") or []
        if not 2 <= len(items) <= 7:
            bad.append("項目要 2～7 個")
        keys = ("label", "value") if t == "bars" else ("label", "a", "b")
        bad += [f"第 {i + 1} 項缺 {k}" for i, it in enumerate(items) for k in keys if it.get(k) is None]
    else:
        n = len(spec.get("x") or [])
        ys = [spec.get("y") or []] if t == "columns" else [s.get("y") or [] for s in spec.get("series") or []]
        if n < 4 or not ys or any(len(y) != n for y in ys):
            bad.append("資料點不夠，或跟標籤數對不上")
        else:
            nums = [v for y in ys for v in y if isinstance(v, (int, float))]
            if nums and max(nums) > 0 and (max(nums) - min(nums)) / max(nums) < .08:
                bad.append("數字幾乎沒有變化，畫出來是一條平線，換一組數據")
    return bad


class TooWide(ValueError):
    """字放不進圖裡。"""


def _fit(fig, ax) -> None:
    """圖上的字不可以被切掉：量每個字的位置，超出畫布就把座標範圍往外放。

    2026-12-22 晚上第一篇正式稿，成對比較那張右邊的「8.2%」「8.5%」被切掉一半。"""
    for _ in range(14):
        fig.canvas.draw()
        boxes = [t.get_window_extent(fig.canvas.get_renderer()) for t in ax.texts if t.get_text()]
        left, right = min((b.x0 for b in boxes), default=W / 2), max((b.x1 for b in boxes), default=W / 2)
        if left >= 10 and right <= W - 10:
            for i, a in enumerate(boxes):
                for b in boxes[i + 1:]:
                    if min(a.x1, b.x1) - max(a.x0, b.x0) > 4 and min(a.y1, b.y1) - max(a.y0, b.y0) > 4:
                        raise TooWide("圖上的字疊在一起，減少標示或縮短標籤")
            return
        lo, hi = ax.get_xlim()
        ax.set_xlim(lo - (hi - lo) * .06 * (left < 10), hi + (hi - lo) * .06 * (right > W - 10))
    raise TooWide("字太長，放不進圖裡，縮短標籤")


def fits(spec: dict) -> bool:
    """這張圖畫得出來、字也放得下嗎。"""
    import tempfile
    try:
        with tempfile.TemporaryDirectory() as d:
            render(spec, Path(d) / "x.png")
        return True
    except Exception:                                    # noqa: BLE001
        return False


def render(spec: dict, out_path: Path) -> Path:
    bad = check_spec(spec)
    if bad:
        raise ValueError("；".join(bad))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as fm

    f = lambda size, bold=False: fm.FontProperties(fname=str(FONT_TITLE_PATH if bold else FONT_BRAND_PATH), size=size)  # noqa: E731
    t = spec["type"]
    title, note, unit = _wrap(spec["title"], 23), _wrap(spec["note"], 44), spec.get("unit") or ""
    nt, nn = title.count("\n") + 1, note.count("\n") + 1
    body = {"bars": 118 * len(spec.get("items") or []) + 20, "pairs": 218 * len(spec.get("items") or []) + 70}.get(t, 720)
    top, bottom = 56 + 78 * nt + (58 if unit else 0) + 26, 40 + 42 * nn + (84 if t in ("columns", "lines") else 16)
    H = top + body + bottom
    fig = plt.figure(figsize=(W / DPI, H / DPI), dpi=DPI, facecolor="white")
    y = lambda px: 1 - px / H  # noqa: E731
    fig.text(.045, y(56), title, fontproperties=f(41, True), color=INK, va="top", linespacing=1.32)
    if unit:
        fig.text(.045, y(56 + 78 * nt), unit, fontproperties=f(27), color=SOFT, va="top")
    fig.text(.045, (22 + 42 * nn) / H, note, fontproperties=f(21), color=SOFT, va="top", linespacing=1.4)
    fmt = spec.get("fmt") or "{:,.1f}"

    if t in ("bars", "pairs"):
        ax = fig.add_axes([.045, bottom / H, .91, body / H]); ax.axis("off")
        items = spec["items"]
        if t == "bars":
            m = max(it["value"] for it in items)
            ax.set_xlim(0, 1); ax.set_ylim(len(items), 0)
            for i, it in enumerate(items):
                w = max(.004, it["value"] / m * .78)
                ax.text(0, i + .27, it["label"], fontproperties=f(27, bool(it.get("hi"))), color=INK, va="center")
                ax.barh(i + .7, w, height=.4, color=HI if it.get("hi") else BASE)
                ax.text(w + .012, i + .7, fmt.format(it["value"]), fontproperties=f(31, True), color=HI if it.get("hi") else INK, va="center")
        else:
            lo, hi = min(0, *(min(it["a"], it["b"]) for it in items)), max(max(it["a"], it["b"]) for it in items)
            pad = (hi - lo) * .22; ax.set_xlim(lo - (pad * 1.35 if lo < 0 else 0), hi + pad); ax.set_ylim(len(items) * 3 + .3, -.2)
            for i, it in enumerate(items):
                b = i * 3
                ax.text(0, b + .42, it["label"], fontproperties=f(29, True), color=INK, va="center", zorder=6, transform=ax.get_yaxis_transform(),
                        bbox=dict(facecolor="white", edgecolor="none", pad=5))
                for k, (key, col) in enumerate((("a", BASE), ("b", HI))):
                    v = it[key]; yy = b + 1.12 + k * .78
                    ax.barh(yy, v, height=.62, color=col)
                    ax.text(v + (pad * .09 if v >= 0 else -pad * .09), yy, f"{spec['names'][k]} {fmt.format(v)}", fontproperties=f(27, k == 1),
                            color=HI if k else INK, va="center", ha="left" if v >= 0 else "right")
            if lo < 0:
                ax.axvline(0, color=INK, lw=2)
    else:
        ax = fig.add_axes([.085, bottom / H, .875, body / H])
        n = len(spec["x"]); xs = range(n)
        if t == "columns":
            mk = {m["i"] for m in spec.get("marks") or []}
            ax.bar(xs, spec["y"], width=.86, color=[HI if i in mk else BASE for i in xs]); top_y, ref = max(spec["y"]), spec["y"]
            ax.set_ylim(0, top_y * 1.2)
        else:
            allv = [v for s in spec["series"] for v in s["y"] if v is not None]; top_y = max(allv); lo = spec.get("ymin", 0); ref = spec["series"][0]["y"]
            for s in spec["series"]:
                c = HI if s.get("hi") else LOW
                ax.plot(xs, [float("nan") if v is None else v for v in s["y"]], color=c, lw=6, solid_capstyle="round")
                j = max(i for i, v in enumerate(s["y"]) if v is not None)
                ax.scatter([j], [s["y"][j]], s=210, color=c, zorder=5)
                ax.text(j, s["y"][j] + (top_y - lo) * .055, f"{s['name']} {fmt.format(s['y'][j])}", fontproperties=f(29, True), color=c, ha="right", va="bottom")
                if s.get("hi"):
                    ref = s["y"]
            ax.set_ylim(lo, top_y + (top_y - lo) * .2)
        for m in spec.get("marks") or []:
            if t == "lines" and any(m["i"] == max(i for i, v in enumerate(s["y"]) if v is not None) for s in spec["series"]):
                continue                                 # 線尾已經標了名稱和數值，再標一次會疊在一起
            v = ref[m["i"]]; right = m["i"] > n * .72
            ax.annotate(m["text"], (m["i"], v), xytext=(0, 16), textcoords="offset points", fontproperties=f(26, True), color=INK,
                        ha="right" if right else "left" if m["i"] < n * .2 else "center", va="bottom", linespacing=1.25)
        tk = spec.get("ticks") or list(range(0, n, max(1, n // 6)))
        ax.set_xticks(tk); ax.set_xticklabels([spec["x"][i] for i in tk])
        for lab in [*ax.get_xticklabels(), *ax.get_yticklabels()]:
            lab.set_fontproperties(f(24)); lab.set_color(SOFT)
        ax.yaxis.grid(True, color=GRID, lw=2); ax.set_axisbelow(True); ax.tick_params(length=0, pad=10)
        ax.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(4))
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.set_xlim(-.8, n - .2)
    _fit(fig, ax)
    out_path = Path(out_path); out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, facecolor="white"); plt.close(fig)
    return out_path
