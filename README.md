# cutout-skill

把生成或拍攝的主體變成真的透明 PNG。角色立繪、表情與服裝差分、道具、貼圖，凡是要疊到別的圖上的素材都適用。

skill 本體是 [SKILL.md](SKILL.md)，收四段流程與各段踩過的坑：選底色 → 生圖 → key 掉 → 驗收。`cutout.py` 是配套腳本。

## 安裝

```bash
git clone https://github.com/yazelin/cutout-skill ~/cutout-skill
ln -s ~/cutout-skill ~/.claude/skills/cutout
```

Codex / Gemini 這類其他 agent 直接讀 `SKILL.md` 照用法執行 `cutout.py` 即可，不綁 Claude。

依賴：`numpy`、`Pillow`、`scipy`。

## 用法

```bash
python3 cutout.py key raw.png -o cutout.png        # 平底色原圖 -> 透明 PNG，自動判綠幕/洋紅幕
python3 cutout.py key raw.png --key magenta --fuzz 15 --erode 1
python3 cutout.py key raw.png --key '#0000FF'                # 第三色要自己指定，任何有色度的都行
python3 cutout.py despill upscaled.png --key green # 放大或縮圖之後再修一次色邊
python3 cutout.py check cutout.png --key green     # 驗收：四角、alpha 分佈、殘留色邊、對照圖
python3 cutout.py demo                             # 自檢
```

## 三個最會反覆踩到的坑

- **自動判幕只認綠幕與洋紅幕。** 判到別的顏色就擋下來重生。第三色要自己傳 `--key #RRGGBB`，藍、青、黃都做得起來；黑、白、灰沒有色度，會直接報錯。
- **髮絲靠 alpha 解覆蓋率才留得住。** `α = 1 - score / score_純幕`。砍到底的門檻要量四角實際分數的最小值，用理想幕色算會讓背景留一層薄霧。
- **底色跟主體撞色，那塊會被靜默吃掉。** 不報錯，貼白底看起來像模型畫錯顏色。驗法是貼到對照底色上，或數不透明像素。
- **只做色偏平衡會把純綠變成青色。** 要先做經典 despill 把 key 通道壓回去。
- **每一次重採樣之後綠會長回來。** 順序是「先去綠 → 放大 → 再去綠」，縮圖後也要再一次。

## 授權

MIT © 林亞澤

---

<p align="center">
  <a href="https://github.com/yazelin">GitHub</a> ·
  <a href="https://www.facebook.com/yaze.lin.gm">Facebook</a> ·
  <a href="https://buymeacoffee.com/yazelin">請亞澤喝咖啡</a>
</p>
