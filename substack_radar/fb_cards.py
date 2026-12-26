"""FB 貼文的兩張圖卡。

2026-12-26 信哥看了原本的卡（「AI 改字零成本／誰敢簽字？」）：前半跟後半像是分開的，沒有潤滑、沒有人在講話的感覺；
同一篇的文章標題他反而覺得有人味。原因是規則逼寫手把鉤子縮成兩行、每行 8 個字，再把數字單獨抽出來放大。所以改成：
  1. 第一張直接放文章標題，不另外寫標語。
  2. 第二張放一句完整的話，數字留在句子裡，只標成紅色。
  3. 換行由 line_break 挑唸得順的地方；寫手不用再管「／」。
不變的（2026-09-19）：每張只放一件事、大字；放不下就退回，不用「…」截斷、不壓到框外。
為什麼是 2:1 橫圖（1600×800）：FB 兩圖貼文如果是橫圖會上下疊、每張滿版寬，手機上字最大；直圖或方圖會左右並排、每張只剩半寬。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from src.cover_renderer import FONT_BRAND_PATH, FONT_TITLE_PATH, _load_font
from src.character_cover_meta import _CREAM, _INK, _SIENNA, _STONE, _fit_char

W, H = 1600, 800
SAFE = 64            # 任何字都不能進入這圈邊界（容忍 FB 小幅裁切）
M = 100              # 版面左右留白
PAGE_NAME = "主力爸爸我錯了"
CTA = "更多文章  hsin73.substack.com"      # 畫圖卡時文章可能還是草稿，不能寫「完整版」（2026-12-26）

POINT_MIN_CHARS, POINT_MAX_CHARS = 12, 48
LINE_SEP = "／"                          # 舊的寫法會帶這個換行記號，畫之前拿掉
_AMOUNT = re.compile(r"\d[\d,]*(?:\.\d+)?(?:\s?[–\-~]\s?\d[\d,]*(?:\.\d+)?)?\s?(?:%|％|(?:億|兆|萬)?(?:美元|元|人|戶|張)|億|兆|萬|倍|成|歲|個月|小時|分鐘|天|年|家|篇|次|顆|座)?")


class LayoutError(ValueError):
    """文字放不進版面。訊息會原封不動變成給寫手的工單。"""


@dataclass
class _Fit:
    font: object
    lines: list
    line_h: int


def visible_len(text: str) -> int:
    return len("".join((text or "").split()))


def plain(text: str) -> str:
    """拿掉換行記號和多餘的空白。"""
    return re.sub(r"\s+", " ", (text or "").replace(LINE_SEP, "")).strip()


def key_amount(sentence: str, figure: str = "") -> str:
    """句子裡要標紅的那個數字：寫手指定的優先，不然用最後一個（重點通常在句尾）。單獨的年份不標。"""
    year = lambda x: re.fullmatch(r"(?:19|20)\d\d ?年?", x)      # noqa: E731
    figure = plain(figure)
    if figure and figure in sentence and not year(figure):
        return figure
    found = [x for x in (m.group(0).strip() for m in _AMOUNT.finditer(sentence)) if not year(x)]
    return found[-1] if found else ""


def _fit(draw, text, *, max_w, max_h, sizes, max_lines, path=FONT_TITLE_PATH):
    """字級和換行一起挑（line_break）。放不下回 None。"""
    from substack_radar.line_break import best_fit

    ruler = _load_font(path, 100)
    got = best_fit(text, em=lambda s: draw.textlength(s, font=ruler) / 100, sizes=sizes, max_w=max_w, max_h=max_h, max_lines=max_lines, leading=1.25)
    return _Fit(_load_font(path, got[0]), got[1], int(got[0] * 1.25)) if got else None


def _draw_lines(draw, fit: _Fit, x, y, fill, boxes, red: str = ""):
    for ln in fit.lines:
        draw.text((x, y), ln, font=fit.font, fill=fill)
        if red and red in ln:                            # 數字留在句子裡，只換顏色
            draw.text((x + draw.textlength(ln[:ln.rindex(red)], font=fit.font), y), red, font=fit.font, fill=_SIENNA)
        boxes.append(draw.textbbox((x, y), ln, font=fit.font))
        y += fit.line_h
    return y


def _check_safe(boxes, label, avoid=None):
    for x0, y0, x1, y1 in boxes:
        if x0 < SAFE or y0 < SAFE or x1 > W - SAFE or y1 > H - SAFE:
            raise LayoutError(f"{label}畫出安全區（{int(x0)},{int(y0)}–{int(x1)},{int(y1)}），請縮短。")
        if avoid and x0 < avoid[2] and x1 > avoid[0] and y0 < avoid[3] and y1 > avoid[1]:
            raise LayoutError(f"{label}的文字壓到角色，請縮短。")


def _base(draw):
    draw.rectangle((0, 0, W, 14), fill=_SIENNA)


def _brand(draw, boxes, text=PAGE_NAME, x=M):
    font = _load_font(FONT_BRAND_PATH, 30)
    draw.line((x, H - 128, x + 88, H - 128), fill=_SIENNA, width=6)
    draw.text((x, H - 116), text, font=font, fill=_STONE)
    boxes.append(draw.textbbox((x, H - 116), text, font=font))


def _chip(draw, x, y, label, boxes):
    font = _load_font(FONT_BRAND_PATH, 34)
    tw = draw.textlength(label, font=font)
    draw.rounded_rectangle((x, y, x + tw + 44, y + 60), radius=14, fill=_STONE)
    draw.text((x + 22, y + 11), label, font=font, fill=_CREAM)
    boxes.append((x, y, x + tw + 44, y + 60))
    return y + 60


def hook_card(hook: str, *, column: str, character_asset: Path, anchor: str, source_options=()):
    """第一張：專欄標籤＋文章標題＋（原始節目一行）＋角色。

    source_options 由長到短，例如（「原始節目｜My First Million・1 小時 26 分」,
    「原始節目｜My First Million」）。挑第一個放得進一行的；都放不下就不畫——
    出處在貼文內文一定有，圖卡上這行是加分項，不能為了它跑版。"""
    from PIL import Image, ImageDraw

    hook = plain(hook)
    img = Image.new("RGB", (W, H), _CREAM)
    d = ImageDraw.Draw(img)
    _base(d)
    boxes: list = []

    char_col = 560
    cut = _fit_char(character_asset, char_col - 40, H - 150, anchor)
    if anchor == "left":
        cx = M + (char_col - cut.width) // 2 - 40
        tx0, tx1 = M + char_col, W - M
    else:
        cx = W - M - char_col + (char_col - cut.width) // 2 + 40
        tx0, tx1 = M, W - M - char_col
    cy = H - 40 - cut.height
    img.paste(cut, (cx, cy), cut)
    char_box = (cx, cy, cx + cut.width, cy + cut.height)

    top = _chip(d, tx0, 100, column, boxes) + 44
    src_font = _load_font(FONT_BRAND_PATH, 36)
    source_line = next((opt for opt in source_options
                        if opt and d.textlength(opt, font=src_font) <= tx1 - tx0), "")
    src_h = 70 if source_line else 0
    fit = _fit(d, hook, max_w=tx1 - tx0, max_h=H - top - 150 - src_h, sizes=range(140, 71, -4), max_lines=4)
    if fit is None:
        raise LayoutError(f"標題 {visible_len(hook)} 字，在圖卡上排不下。" if hook else "沒有標題。")
    block_h = len(fit.lines) * fit.line_h + src_h
    y = top + max(0, (H - top - 150 - block_h) // 2)
    y = _draw_lines(d, fit, tx0, y, _INK, boxes)
    if source_line:
        d.text((tx0, y + 18), source_line, font=src_font, fill=_STONE)
        boxes.append(d.textbbox((tx0, y + 18), source_line, font=src_font))
    _brand(d, boxes, x=tx0)
    _check_safe(boxes, "鉤子卡", avoid=char_box)
    return img


def scene_card(cover: Path):
    """第一張：封面是整張畫的時候，直接放畫（裁成 2:1），字留給第二張。"""
    from PIL import Image

    img = Image.open(cover).convert("RGB")
    img = img.resize((W, round(img.height * W / img.width)), Image.LANCZOS)
    top = max(0, round((img.height - H) * 0.4))              # 上面少裁一點，免得切到天線和耳朵
    return img.crop((0, top, W, top + H))


def point_card(point: str, *, figure: str = "", title: str = ""):
    """第二張：一句完整的話，裡面那個數字標成紅色。title 有給就放在最上面，像朋友先問、這句接著答。"""
    from PIL import Image, ImageDraw

    point = plain(point)
    if not POINT_MIN_CHARS <= visible_len(point) <= POINT_MAX_CHARS:
        raise LayoutError(f"第二張那句話 {visible_len(point)} 字，要 {POINT_MIN_CHARS} 到 {POINT_MAX_CHARS} 字。")
    img = Image.new("RGB", (W, H), _CREAM)
    d = ImageDraw.Draw(img)
    _base(d)
    boxes: list = []
    area_top, area_bottom = 100, H - 150
    if title:
        small = _fit(d, plain(title), max_w=W - 2 * M, max_h=60, sizes=range(46, 31, -2), max_lines=1, path=FONT_BRAND_PATH)
        if small:
            _draw_lines(d, small, M, 96, _STONE, boxes)
            area_top = 190
    fit = _fit(d, point, max_w=W - 2 * M, max_h=area_bottom - area_top, sizes=range(112, 63, -4), max_lines=4)
    if fit is None:
        raise LayoutError("第二張那句話在圖卡上排不下，請縮短。")
    y = area_top + max(0, (area_bottom - area_top - len(fit.lines) * fit.line_h) // 2)
    _draw_lines(d, fit, M, y, _INK, boxes, red=key_amount(point, figure))
    _brand(d, boxes, f"{PAGE_NAME}    {CTA}")
    _check_safe(boxes, "重點卡")
    return img


def render_pair(*, hook: str, point: str, figure: str, column: str, mode: str,
                topic_category: str, title: str, out_dir: Path, source_options=()) -> list[Path]:
    """產出兩張卡，回傳檔案路徑。任何一張排不下就丟 LayoutError。"""
    from src.image_brain import _anchor_gaze, pick_character, pick_expression
    from substack_radar.character_cover import _find_asset

    char = pick_character(topic_category, mode, title)
    asset = _find_asset(char, pick_expression(topic_category, mode, title, character=char))
    if asset is None:
        raise LayoutError(f"找不到角色素材（{char}）。")
    anchor, _ = _anchor_gaze(title)
    out_dir.mkdir(parents=True, exist_ok=True)
    drawn = (out_dir / "cover_scene.txt").exists() and (out_dir / "cover.png").exists()
    first = scene_card(out_dir / "cover.png") if drawn else hook_card(hook, column=column, character_asset=asset, anchor=anchor, source_options=source_options)
    paths = []
    for name, img in (("fb_card1.png", first), ("fb_card2.png", point_card(point, figure=figure, title=hook if drawn else ""))):
        path = out_dir / name
        img.save(path, "PNG", optimize=True)
        paths.append(path)
    return paths
