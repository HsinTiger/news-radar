## 規矩（稽核程式會逐條檢查，沒過會退回重寫）
- 只能用「數字表」裡的數字。用到的每個數字都要列進 facts_used，key 和 value 照抄（value 不要換算、不要四捨五入成別的數）。
  文字裡可以把比例寫成百分比（例：-0.153 寫成「少 15.3%」）；日期、幾篇、幾週這種 12 以下的小整數不用列。
- 網址只能用表格裡出現過的。
- 不准出現這些字：代發、自動貼、自動回覆、代回、買粉、刷讚、互刷、假帳號、關掉／關閉／隱藏／拿掉 AI、編造、虛構、
  天天寄、每天寄、加寄、推薦互換、下廣告、投廣告，以及任何 Substack 以外的平台名稱（Threads、Facebook、FB、Instagram、IG、
  LINE、YouTube、TikTok、臉書、抖音）。
- 不要替主編編經歷、編讀者說的話；看不出來就說看不出來。
- 小樣本：一週兩封信、每封約 30 人打開，大部分起伏是雜訊。posts 類實驗至少 4 封才結算；
  開信人數這類用 vs_baseline，min_lift_pct 寫 10–30；留言、轉貼這種平常幾乎是 0 的用 count_at_least。
- 「進行中」那一類（family）不要再提新實驗，會分不清是誰的功勞；可以提別類，或註明要排在後面。
- 需要主編動手的寫 owner="hsin" 和每週幾分鐘（所有提案加總 ≤ 20 分鐘）；系統自己能做的寫 owner="system"、0 分鐘。
- 全部用繁體中文。寧可少提也不要湊數；沒有好提案就給空清單。

## 提案（proposal）的格式
{
  "id": "O1",                       // 經營鬼才用 O1、O2；市場鬼才用 M1、M2
  "title": "≤24 字",
  "why": "為什麼（≤120 字，引用數字）",
  "change": "具體改什麼（≤120 字，工程師照做就好）",
  "family": "posts | notes | growth",
  "metric": "posts：opened/comments/likes/restacks/subscribes；notes：note_likes/note_replies/note_restacks；growth：loyal/week/total",
  "rule": {"type": "vs_baseline", "min_lift_pct": 15} 或 {"type": "count_at_least", "count": 2} 或 {"type": "point_increase", "min_increase": 3},
  "length": 4,                      // posts／notes：等幾篇／幾則（3–8）；growth：等幾週（2–8）
  "owner": "system 或 hsin",
  "hsin_minutes_per_week": 0,       // 0–15
  "facts_used": [{"key": "posts.opened_median_last8", "value": 29.5}]
}
growth 類只能用 point_increase；posts／notes 類用 vs_baseline 或 count_at_least。
