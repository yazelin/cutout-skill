---
name: cutout
description: Use when a generated or photographed subject must become a genuinely transparent PNG — character portraits, expression and outfit variants, props, stickers, anything that will sit on top of another image. Covers backdrop colour choice, keying, spill repair, upscaling order, and the verification that catches silently eaten regions. Triggers: 去背, 透明 PNG, chroma key, 綠幕, 洋紅幕, 白邊, 綠邊, 髒邊, 貼圖去背, 立繪去背, 主體變透明, 模型畫錯顏色.
---

# 平底色去背

主體要疊到別的圖上時，交出去的必須是真的透明 PNG。這份 skill 收的是四段流程與各段踩過的坑：**選底色 → 生圖 → key 掉 → 驗收**。

腳本 `cutout.py` 三個子命令對應後三段，跑 `python3 cutout.py demo` 自檢。依賴 numpy、Pillow、scipy。

## 第一步：選底色

**不要叫模型出透明圖或無背景圖。** 它會回你烤死的棋盤格、一層灰霧，或一圈光暈，貼到真的背景上就顯髒。要的是主體單獨站在一片平底色上。

**底色不能跟主體上任何顏色靠近。** 撞到的話那一塊會被一起吃掉，而且**不會報錯**：整片變透明。最難察覺的是去背成品通常貼白底看，透明區顯示成白或灰，看起來像模型把那個東西畫成灰色。曾經為此連生四輪、把顏色寫成 hex、在 prompt 裡寫 NEVER grey，全都沒用，因為問題不在生圖那一端。

實例：黑洞先生戴卡其色禮帽，key 色用黃色 `#ffff00`，帽子被吃掉；換洋紅 `#ff00ff` 一次就對。

選法：先列出主體的所有顏色，挑一個色相離最遠的。慣用兩支備援，綠 `#00FF00` 與洋紅 `#FF00FF`，主體偏綠就改洋紅，主體偏粉紫就用綠。純藍或純綠的主體兩支都別硬用，換第三色。

**同一個角色的整套素材共用一支底色。** 基本立繪與每張表情、服裝、姿勢差分都用同一支，才會用同一組參數切出來、對得齊。

場景背景圖是例外，那是整幅畫面，不需要去背。

## 第二步：生圖時把話說死

prompt 裡明講：單一平底色背景、均勻打光、邊緣清晰、**不要投影、不要地面、不要漸層、不要暈影、不要反射、主體不要碰到畫面邊緣**。

主體碰到畫面邊緣會讓第三步的 flood-fill 從那個缺口灌進主體內部。

## 第三步：key 掉

```bash
python3 cutout.py key raw.png -o cutout.png          # 四角判幕別,只認綠幕與洋紅幕
python3 cutout.py key raw.png --key magenta --fuzz 15 --erode 1
```

**預設走保守路線：只認綠幕與洋紅幕兩支。** 四角判出來是白底、照片底或其他顏色時直接擋下不做，要你回去換底色重生一張。猜一個顏色硬 key 的下場就是第一步那個坑，整片主體被靜默吃掉而且不報錯。真的要用第三色請明確傳 `--key #RRGGBB`，責任在你。判到是綠或洋紅之後，實際 key 色取四角中位數，因為模型不會給你精準的 `#00FF00`。

實作上的三條規矩：

1. **從邊界 flood-fill，不要刪掉所有相符像素。** 眼白、瞳孔反光、主體內部跟底色同色的小物，靠這條才留得住。`cutout.py` 用連通區域標記，只清掉碰到畫面邊界的那些。
2. **補邊 padding 要填 key 色。** 把方形切圖塞進長方框這類操作，補出來的空白填白色的話，後面 chroma 吃不掉，成品就帶一圈白邊。
3. **不要對已經去背的圖再 key 一次。** 髒邊會疊上去。重做永遠回到原始圖重算，不要從上一版疊。

殘留色邊的修法是經典 despill，把 key 佔的通道壓回其他通道的水準：綠幕就是 `g = min(g, max(r, b))`。**只做色偏平衡會把純綠 `(106,214,31)` 壓成青色**，因為 g 被降到跟 b 齊平，所以 despill 這步一定要先做。

despill 只在 alpha 邊界往內兩像素的環帶內動手（`--band`）。全圖套用會把畫面裡本來就該是綠的東西洗成灰青，托特包上的綠色台灣島、玉墜都中過。主體的輪廓線本身就帶 key 色的話，回第一步換底色，不要靠調參數硬解。

## 第四步：驗收

```bash
python3 cutout.py check cutout.png --key green
```

會印出四角 alpha、全透明／半透明／不透明像素數、環帶內的殘留色邊像素數、「背景沒去乾淨」判定，並輸出一張 `-on-magenta.png` 對照圖。

「背景沒去乾淨」抓兩種特徵，移植自 line-sticker-studio 的上架防呆：整張沒有任何透明像素；或者不透明區的外接框周邊幾乎全不透明、顏色又平得像一張卡片，那就是白底或照片底原封不動留著。只檢查「是否全不透明」不夠，因為補邊的 padding 填了 key 色，白底圖去背後照樣會有透明的邊條。主體本身就是矩形（招牌、卡片、UI 截圖）時這欄會誤判，忽略它、改看四角與殘留色邊。

**負控制是這一步的重點。** 貼到棋盤格或白底上看不出「整片被吃掉」，要貼一個跟主體與底色都遠的顏色，透明區才會現形。或者直接數不透明像素：修好前後的差值就是被吃掉的量（帽子那次從 30k 變 51k）。

**驗證指標會說謊。** 用 `(g-b)-0.15r` 判斷綠殘留，會在像素剛好變成青色時歸零，指標過了、圖其實壞了。要量的是「原本綠佔優的那批像素最後變成什麼色」，並配反向對照 `g>=b and r>=g`。`cutout.py demo` 裡就是這麼寫的。

肉眼那關也要過：四角全透明、髮絲與刀鋒邊緣沒有色圈、細節（髮絲、眼鏡腳、背帶）還在、主體沒被裁到。邊髒就換容差重切，不要把髒邊送出去。

## 放大與縮圖

**縮放一定要在 premultiplied alpha 下做。** 去背之後，透明像素的 RGB 還是那支底色，
直接 LANCZOS 縮放會把那些底色混回邊緣。實測：單張 key 完只有 0.07% 殘留色邊，
縮放並貼進統一畫布之後變成 2 到 5%，而且每一張都中。

```python
a = np.asarray(im, np.float32); al = a[..., 3:4] / 255.0
pre = np.concatenate([a[..., :3] * al, a[..., 3:4]], -1)      # 先乘上 alpha
r = np.asarray(Image.fromarray(pre.round().astype(np.uint8), "RGBA")
               .resize((w, h), Image.LANCZOS), np.float32)
al2 = np.clip(r[..., 3:4] / 255.0, 1e-4, 1.0)
rgb = np.clip(r[..., :3] / al2, 0, 255)                        # 再除回來
```

這一步做完再 despill，殘留色邊回到 0.1 到 0.5%。

**每一次重採樣之後都要再 despill 一次。** ESRGAN 放大、Lanczos 縮圖、unsharp 都會在邊緣製造新的通道 overshoot，綠會長回來。順序永遠是「先去綠 → 放大 → 再去綠」，縮圖後再一次：

```bash
python3 cutout.py despill upscaled.png --key green
```

放大用 Real-ESRGAN，不要用生成模型。`realesrgan-ncnn-vulkan` 在 `~/.local/bin`，權重在 `~/.local/share/realesrgan/models`，`-n realesrgan-x4plus-anime -s 4`，保留 alpha、內建重疊分塊沒接縫。gpt-image / nanobanana 輸出上限約 1024×1536，拿來放大是降級。切兩半分別生成再拼也不行，兩半各自重畫，接縫對不起來。

## 上架前的批次審計

背景沒去乾淨是 LINE 貼圖第一大退件原因。整包出貨前逐張跑 `check`，不透明佔比異常或殘留色邊不為零的張要點名重做。`line-sticker-studio` 的做法可以參考：匯入時自動辨識綠幕／洋紅幕並切換 key 色，不是 chroma 背景就先警告；匯出前逐張透明度審計；放大視窗提供門檻／羽化／亮度／色彩優勢／侵蝕五支滑桿即時重算，且永遠從原始切圖重來。

## 更難的情況

被咬爛的髮絲要重建時，做局部生成式修復：切小塊 → 透明區填**純中性灰**（自己指定底色，之後可精確扣掉）→ 送生成 → `cv2.findTransformECC` 仿射對齊 → 羽化貼回。ECC 要到 0.98 才算對準，而且對齊時兩邊必須是同一個底色，拿黑底對灰底會掉到 0.68。皮膚類可以用「原圖 alpha 當遮罩只換顏色」；髮絲類不行，重畫的是另一組線，兩邊對不上會把底色刷進原本的髮絲，要連 alpha 一起換整區。臉會被重畫走樣，遮罩要把臉排除。參考腳本 `patch_back.py` / `patch_hair.py` 在 `~/taiwan-people/tmp/`。

## 授權

MIT © 林亞澤
