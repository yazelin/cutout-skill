#!/usr/bin/env python3
"""平底色去背:key 掉背景、修殘留色邊、驗收。用法與心法見 SKILL.md。

三個子命令:
  key      平底色原圖 -> 透明 PNG(邊界 flood-fill + 羽化 + 邊帶 despill)
  despill  已去背 PNG 的殘留色邊再修一次(放大/縮圖之後必跑)
  check    驗收:四角、alpha 分佈、殘留色邊像素數,並輸出對照底色合成圖
  demo     自檢
"""
import argparse
import sys

import numpy as np
from PIL import Image
from scipy import ndimage

NAMED = {"green": (0, 255, 0), "magenta": (255, 0, 255), "chroma": (0, 177, 64)}


def parse_key(s):
    if s in NAMED:
        return np.array(NAMED[s], np.float32)
    s = s.lstrip("#")
    return np.array([int(s[i:i + 2], 16) for i in (0, 2, 4)], np.float32)


def corner_px(rgb):
    """四角各取一小塊,攤平成像素清單。判幕別與量幕色分數都用同一批取樣。"""
    h, w = rgb.shape[:2]
    n = max(2, min(8, h // 4, w // 4))
    patches = [rgb[:n, :n], rgb[:n, -n:], rgb[-n:, :n], rgb[-n:, -n:]]
    return np.concatenate([p.reshape(-1, 3) for p in patches])


def detect_plate(rgb):
    """從四角判斷用的是綠幕還是洋紅幕，回 ("green"|"magenta"|None, 取樣色)。

    保守路線：只認這兩支。白底、照片背景、其他色一律回 None 讓上層擋下來，
    不要猜一個顏色硬 key，那會靜默吃掉主體。要用第三色請明確傳 --key #RRGGBB。
    """
    px = corner_px(rgb)
    r, g, b = np.mean(px, axis=0)
    sampled = np.median(px, axis=0)              # 取中位數當實際 key 色,模型不會給你精準的 #00FF00
    if (g - max(r, b)) / 255 > 0.25:
        return "green", sampled
    if (min(r, b) - g) / 255 > 0.25:
        return "magenta", sampled
    return None, sampled


def edge_band(alpha, px):
    """alpha 邊界往內 px 的環帶。殘留色只住在這裡,所以只在這裡動手。"""
    if px <= 0:
        return np.ones(alpha.shape, bool)
    solid = alpha > 200
    return solid & ~ndimage.binary_erosion(solid, iterations=px)


def despill(rgb, key, band):
    """經典 despill:把 key 佔的通道壓回其他通道的水準。

    純綠只做色偏平衡會變青(g 被壓到跟 b 齊平),所以這步一定要先做。
    """
    out = rgb.copy()
    ki = [i for i in range(3) if key[i] > 128]
    oi = [i for i in range(3) if i not in ki]
    if not ki or not oi:
        return out
    if len(ki) == 1:
        c, = ki
        fixed = np.minimum(rgb[..., c], np.max(rgb[..., oi], axis=-1))
        out[..., c] = np.where(band, fixed, rgb[..., c])
    else:
        over = np.clip(np.mean(rgb[..., ki], axis=-1) - np.max(rgb[..., oi], axis=-1), 0, None)
        for c in ki:
            out[..., c] = np.where(band, np.clip(rgb[..., c] - over, 0, 255), rgb[..., c])
    return out


def key_out(path, out, key="auto", fuzz=12.0, feather=0.6, erode=0, band=2,
            keep_thin=0.08, min_key=50, max_other=110, dominance=1.7, keep_hole=0.002):
    im = Image.open(path).convert("RGBA")
    a = np.array(im, np.float32)
    rgb = a[..., :3]
    if key == "auto":
        plate, k = detect_plate(rgb)
        if plate is None:
            hexed = "#" + "".join(f"{int(round(v)):02X}" for v in k)
            raise SystemExit(
                f"四角背景色 {hexed} 看起來不是綠幕或洋紅幕，去背很可能失敗。\n"
                "改用綠幕或洋紅幕重生一次，或確定要硬做的話明確指定 --key #RRGGBB。"
            )
    else:
        k = parse_key(key)

    # 任何有色度的 key 色都吃得下,不是只有綠與洋紅。
    # 綠幕的 ki=[g]、oi=[r,b],算出來就是舊版的 (g - max(r,b));
    # 洋紅幕的 ki=[r,b]、oi=[g],算出來就是舊版的 (min(r,b) - g)。兩者行為一模一樣。
    # 舊版寫死通道優勢,純藍 (0,0,255) 會掉進洋紅那一支算成 (min(r,b) - g) = 0,
    # 於是一個像素都不會被去掉,而且不報錯——藍幕圖整張原封不動回來。
    ki = [i for i in range(3) if k[i] > 128]
    oi = [i for i in range(3) if i not in ki]
    if not ki or not oi:
        hexed = "#" + "".join(f"{int(round(v)):02X}" for v in k)
        raise SystemExit(
            f"key 色 {hexed} 沒有色度（黑、白、灰都是），chroma key 抓不到它。\n"
            "換一支有色度的底色重生一張。真的只有黑白底可用的話，chroma key 不是對的工具，\n"
            "改用從畫面邊界 flood-fill 的方式,並且注意主體上同樣是黑或白的部位會被一起吃掉。"
        )
    hi = np.min(rgb[..., ki], axis=-1)              # key 佔的通道裡最弱的那一支
    lo = np.max(rgb[..., oi], axis=-1)              # 其餘通道裡最強的那一支
    score = (hi - lo) / 255.0
    pure = (hi >= min_key) & (lo <= max_other) & (hi >= lo * dominance)
    dominant = hi > lo

    # alpha 是覆蓋率,用解的不是用猜的。
    # 像素 p = α·F + (1-α)·K,hi 與 lo 都對 α 線性,所以 score 也對 α 線性:
    # α=1 時 score 是主體自己的分數(非 key 色的主體 <= 0),α=0 時 score 等於純幕的分數 sp。
    # 取 score_F=0 當基準,就得到 α = 1 - score/sp。
    # 實測:深髮 (30,30,30) 混綠幕,score 剛好等於 1-α,反推回來就是 α 本身。
    #
    # 舊版的斜坡只開在 soft=0.05 到 hard=0.25 之間,而純綠幕的分數是 1.0,
    # 於是半透明的髮絲(混一半綠,分數約 0.5)一律被判成純背景砍成全透明,
    # 柔邊全靠事後高斯模糊假裝,模糊救不回已經砍掉的髮絲。
    sp = float((np.min(k[ki]) - np.max(k[oi])) / 255.0)
    matte = 255.0 * np.clip(1.0 - score / max(sp, 1e-3), 0.0, 1.0)
    # key 色沒有佔優的像素就是主體,不要碰它(主體上本來就偏那個色的東西才不會被洗掉)
    alpha = np.where(dominant, matte, 255.0)
    # 夠純的幕色一律砍到底,免得大片背景留下一層薄霧。
    #
    # 門檻不可以用理想幕色算。detect_plate 取的是四角的中位數,抽到的是最純的那批;
    # 實際背景因為雜訊與暗角會低一截(實測一張綠底圖:理想 0.867,實際四角 0.749),
    # 拿理想值當門檻的話整片背景會拿到 9 到 14% 的薄霧,四角就不是全透明了。
    # 所以門檻取「實際被判為純幕的那些像素」的下緣分位數,再往下讓 keep_thin。
    # 覆蓋率淡到低於幕色本身的雜訊底線的髮絲救不回來,那是物理上的極限,不是參數問題。
    cpx = corner_px(rgb)
    chi = np.min(cpx[:, ki], axis=-1)
    clo = np.max(cpx[:, oi], axis=-1)
    # 取最小值不是分位數:四角每一個像素都必須被清成全透明,
    # 分位數會漏掉最暗的那幾顆,check 的「四角全透明」就會是 False。
    cut = float(np.min((chi - clo) / 255.0)) - keep_thin
    alpha = np.where(pure & (score >= cut), 0.0, alpha)

    # 全域門檻會把主體內部同色的小東西(眼白、瞳孔反光、配件)一起挖掉,
    # 所以再用連通區域把「不連到畫面邊界而且夠小」的洞補回不透明。
    keyed = alpha < 255
    lab, n = ndimage.label(keyed)
    if n:
        border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
        sizes = ndimage.sum(keyed, lab, range(1, n + 1))
        limit = max(keep_hole * lab.size, 256)   # 小圖也要護得住眼白
        # 補回不透明是為了保住眼白、瞳孔反光這種被主體包住的同色小物。
        # 但主體縫隙間露出來的一小塊背景也符合「不連邊界又夠小」,補回去就變成
        # 一塊沒去乾淨的色斑(實測:披風縫隙 1647 px 的純綠被留下來)。
        # 所以補之前先看它的顏色:夠純的 key 色就不補,不管多小。
        # 判準用整塊的最大值,不是平均。有陰影的窄縫裡暗幕色與純幕色混在一起,
        # 平均會被暗的那半拉下來,整塊就被當成「同色小物」補回不透明
        # (實測:關羽手與刀桿之間的縫隙,暗藍 0.41 混純藍 0.95,平均落在 0.5 以下,
        #  114 px 的藍被留在腰間)。只要塊裡有任何一顆是夠純的幕色,那就是縫隙露出的背景。
        peak = ndimage.maximum(score, lab, range(1, n + 1))
        inner = [i + 1 for i in range(n) if i + 1 not in border]
        restore = [i for i in inner if sizes[i - 1] < limit and peak[i - 1] < sp * 0.5]
        if restore:
            alpha = np.where(np.isin(lab, restore), 255.0, alpha)
        # 塊裡有夠純的幕色 = 縫隙露出的背景。光是「不補回不透明」還不夠,
        # 覆蓋率模型會給那些暗幕色像素半透明,結果是一團半透明的色斑。整塊清掉。
        # 門檻放到 sp*0.3,縫隙邊緣真正的半覆蓋像素還是留著柔邊。
        gaps = [i for i in inner if peak[i - 1] >= sp * 0.5]
        if gaps:
            alpha = np.where(np.isin(lab, gaps) & (score >= sp * 0.3), 0.0, alpha)

    if erode:
        alpha = np.where(ndimage.binary_erosion(alpha > 0, iterations=erode), alpha, 0.0)

    # despill 的範圍是「斜坡碰到的像素」(半透明的那些)再往內 band 格,並且限定 key 色偏強。
    # 舊版只取二值輪廓往內 2px,鑲邊落在環帶外面所以修不到(實測佔輪廓 4 到 7%);
    # 但也不能整張套用,主體本來就該是那個顏色的東西(玉墜、綠色圖案)會被洗成灰。
    fringe = (((alpha > 0) & (alpha < 255)) | edge_band(alpha, band)) & dominant
    a[..., :3] = despill(rgb, k, fringe)
    a[..., 3] = alpha
    Image.fromarray(a.round().astype(np.uint8), "RGBA").save(out)
    return out


def despill_only(path, out, key, band=2):
    a = np.array(Image.open(path).convert("RGBA"), np.float32)
    a[..., :3] = despill(a[..., :3], parse_key(key), edge_band(a[..., 3], band))
    Image.fromarray(a.round().astype(np.uint8), "RGBA").save(out)
    return out


def background_not_removed(a):
    """背景沒去乾淨的兩種特徵(LINE 第一大退件原因)。移植自 line-sticker-studio。

    a. 整張沒有任何透明像素
    b. 不透明區的外接框周邊幾乎全不透明、且顏色平得像一張卡片,
       代表白底或照片底這種 chroma 咬不動的背景原封不動留著。
       只檢查「是否全不透明」不夠:補邊的 padding 填了 key 色,
       所以連白底圖去背後也會有透明的邊條。
    """
    # ponytail: 主體本身就是矩形(招牌、卡片、UI 截圖)會誤判成特徵 b。
    # 真的要做方形主體時忽略這欄,改看四角與殘留色邊。
    alpha = a[..., 3]
    if not (alpha < 255).any():
        return True, "整張沒有任何透明像素"
    ys, xs = np.nonzero(alpha > 32)
    if len(ys) == 0:
        return False, ""
    y0, y1, x0, x1 = ys.min(), ys.max(), xs.min(), xs.max()
    idx = ([(y0, x) for x in range(x0, x1 + 1)] + [(y1, x) for x in range(x0, x1 + 1)]
           + [(y, x0) for y in range(y0 + 1, y1)] + [(y, x1) for y in range(y0 + 1, y1)])
    if not idx:
        return False, ""
    yy = np.array([p[0] for p in idx]); xx = np.array([p[1] for p in idx])
    op = alpha[yy, xx] > 32
    if op.mean() < 0.85:
        return False, ""
    cols = a[yy[op], xx[op], :3]
    dev = float(np.abs(cols - cols.mean(axis=0)).mean())
    if dev < 18:
        return True, f"不透明區外框像一張純色卡片(色偏差 {dev:.1f} < 18)"
    return False, ""


def check(path, key=None, plate="magenta", band=2):
    a = np.array(Image.open(path).convert("RGBA"), np.float32)
    alpha = a[..., 3]
    corners = [alpha[0, 0], alpha[0, -1], alpha[-1, 0], alpha[-1, -1]]
    total = alpha.size
    rep = {
        "四角 alpha": [int(c) for c in corners],
        "四角全透明": all(c == 0 for c in corners),
        "全透明 px": int((alpha == 0).sum()),
        "半透明 px": int(((alpha > 0) & (alpha < 255)).sum()),
        "不透明 px": int((alpha == 255).sum()),
        "不透明佔比": round(float((alpha == 255).sum()) / total, 4),
    }
    bad, why = background_not_removed(a)
    rep["背景沒去乾淨"] = why if bad else False
    if key:
        k = parse_key(key)
        ki = [i for i in range(3) if k[i] > 128]
        oi = [i for i in range(3) if i not in ki]
        dom = np.mean(a[..., ki], axis=-1) > np.max(a[..., oi], axis=-1) + 8
        rep["殘留色邊 px"] = int((dom & edge_band(alpha, band)).sum())
    # 負控制:貼到對照底色上,透明區才會現形。只看棋盤格或白底會漏掉整片被吃掉的主體
    p = parse_key(plate).astype(np.uint8)
    bg = Image.new("RGBA", Image.open(path).size, (int(p[0]), int(p[1]), int(p[2]), 255))
    comp = path.rsplit(".", 1)[0] + f"-on-{plate}.png"
    Image.alpha_composite(bg, Image.open(path).convert("RGBA")).save(comp)
    rep["對照圖"] = comp
    return rep


def demo():
    # 綠幕上:圓形主體(方形會被「純色卡片」特徵誤判) + 內嵌一顆綠點(眼白替身,不可被吃掉)
    img = np.zeros((60, 60, 3), np.uint8)
    img[:] = (0, 255, 0)
    yy, xx = np.mgrid[0:60, 0:60]
    disc = (yy - 30) ** 2 + (xx - 30) ** 2 <= 15 ** 2
    img[disc] = (200, 40, 40)
    img[28:32, 28:32] = (255, 255, 255)      # 眼白替身:被主體包住,而且不是 key 色
    Image.fromarray(img).save("/tmp/_cut_in.png")
    key_out("/tmp/_cut_in.png", "/tmp/_cut_out.png", key="auto", feather=0, band=2)
    a = np.array(Image.open("/tmp/_cut_out.png"))
    assert a[0, 0, 3] == 0 and a[-1, -1, 3] == 0, "四角應全透明"
    assert a[30, 30, 3] == 255, "主體內被包住的小塊被吃掉了(連通區域保護沒生效)"
    assert tuple(a[30, 30, :3]) == (255, 255, 255), "邊帶以外不該動到顏色"

    # 被主體包住、但顏色就是 key 色的區塊,是縫隙露出來的背景,必須清掉。
    # 舊版把它當「同色小物」補回不透明,結果披風縫隙留下一塊 1647px 的純綠。
    img2 = img.copy()
    img2[40:46, 26:34] = (0, 255, 0)
    Image.fromarray(img2).save("/tmp/_cut_in2.png")
    key_out("/tmp/_cut_in2.png", "/tmp/_cut_out2.png", key="auto", feather=0, band=2)
    a2 = np.array(Image.open("/tmp/_cut_out2.png"))
    assert a2[43, 30, 3] == 0, "主體縫隙裡的 key 色沒被清掉"
    assert a2[30, 30, 3] == 255, "清縫隙時把眼白也清掉了"
    assert a[30, 20, 3] == 255 and tuple(a[30, 20, :3]) == (200, 40, 40), "主體中心應原封不動"

    # 有陰影的窄縫:暗幕色與純幕色混在一起,平均分數會落在門檻以下,
    # 但只要有一顆夠純就是背景,整塊都要清掉。
    img3 = img.copy()
    img3[34:40, 22:28] = (0, 90, 0)          # 陰影裡的暗綠(整塊要完全落在圓盤內才算被包住)
    img3[34:40, 28:34] = (0, 255, 0)         # 同一塊裡的純綠
    Image.fromarray(img3).save("/tmp/_cut_in3.png")
    key_out("/tmp/_cut_in3.png", "/tmp/_cut_out3.png", key="auto", feather=0, band=2)
    a3 = np.array(Image.open("/tmp/_cut_out3.png"))
    assert a3[36, 24, 3] == 0, "縫隙裡的暗幕色沒清掉(平均分數被拉低,整塊被當成同色小物補回去)"
    assert a3[36, 31, 3] == 0, "縫隙裡的純幕色沒清掉"
    assert a3[30, 30, 3] == 255, "清縫隙時把眼白也清掉了"

    # despill 反向對照:綠汙染的邊緣像素修完不得偏青(g>=b 且 r>=g)
    band = np.ones((1, 1), bool)
    for c in [(106, 214, 31), (95, 171, 35), (115, 114, 42)]:
        r, g, b = despill(np.array([[c]], np.float32), parse_key("green"), band)[0, 0]
        assert g >= b and r >= g, (c, (r, g, b))
    for keep in [(237, 213, 191), (56, 48, 48), (255, 255, 255)]:  # 膚色/深髮/白 不動
        got = tuple(despill(np.array([[keep]], np.float32), parse_key("green"), band)[0, 0])
        assert got == keep, (keep, got)
    # 洋紅幕:粉紅色邊被拉回,主體正紅不該被洗白
    r, g, b = despill(np.array([[(255, 120, 255)]], np.float32), parse_key("magenta"), band)[0, 0]
    assert r < 255 and b < 255 and r == b, (r, g, b)

    # 髮絲:半透明的細絲必須留下來,而且 alpha 要接近它真正的覆蓋率。
    # 舊版把混了一半幕色的髮絲判成純背景直接砍成 0,柔邊全靠事後模糊假裝。
    K = np.array([0, 255, 0], np.float32)
    F = np.array([30, 30, 30], np.float32)          # 深色髮絲
    hair = np.zeros((20, 60, 3), np.float32)
    hair[:] = K
    covs = [0.15, 0.25, 0.5, 0.75, 0.9]
    for i, c in enumerate(covs):
        hair[:, 10 + i * 8:12 + i * 8] = c * F + (1 - c) * K
    Image.fromarray(hair.round().astype(np.uint8)).save("/tmp/_cut_hair.png")
    key_out("/tmp/_cut_hair.png", "/tmp/_cut_hair_out.png", key="green", feather=0, band=0)
    ah = np.array(Image.open("/tmp/_cut_hair_out.png"))[..., 3].astype(float) / 255.0
    for i, c in enumerate(covs):
        got = ah[10, 11 + i * 8]
        assert abs(got - c) < 0.06, f"覆蓋率 {c} 的髮絲解成 {got:.3f}"
    assert ah[10, 0] == 0.0, "純幕沒被清成全透明"

    # 第三色:純藍幕。舊版寫死通道優勢,藍會掉進洋紅那一支算成 0 分,整張原封不動。
    blue = np.zeros((60, 60, 3), np.uint8)
    blue[:] = (0, 0, 255)
    blue[disc] = (200, 40, 40)
    blue[28:32, 28:32] = (255, 255, 255)     # 被包住的非 key 色小物,要留住
    blue[40:46, 26:34] = (0, 0, 255)         # 被包住的純 key 色縫隙,要清掉
    Image.fromarray(blue).save("/tmp/_cut_blue.png")
    key_out("/tmp/_cut_blue.png", "/tmp/_cut_blue_out.png", key="#0000FF", feather=0, band=2)
    ab = np.array(Image.open("/tmp/_cut_blue_out.png"))
    assert ab[0, 0, 3] == 0, "藍幕沒被去掉"
    assert ab[30, 20, 3] == 255, "藍幕下主體被吃掉"
    assert ab[30, 30, 3] == 255, "藍幕下被包住的小物沒保住"
    assert ab[43, 30, 3] == 0, "藍幕下被包住的縫隙沒清掉"

    # 沒有色度的 key 色(黑、白、灰)要明確擋下,不可以安靜地什麼都不做
    for dead in ["#000000", "#FFFFFF", "#808080"]:
        try:
            key_out("/tmp/_cut_in.png", "/tmp/_cut_dead.png", key=dead)
            raise AssertionError(f"{dead} 應被擋下")
        except SystemExit as e:
            assert "沒有色度" in str(e), e

    rep = check("/tmp/_cut_out.png", key="green")
    assert rep["四角全透明"] and rep["殘留色邊 px"] == 0, rep
    assert rep["不透明 px"] == int(disc.sum()), rep
    assert rep["背景沒去乾淨"] is False, rep

    # 白底來源:auto 必須擋下來,而非猜一個顏色硬 key
    white = np.full((60, 60, 3), 250, np.uint8)
    white[15:45, 15:45] = (200, 40, 40)
    Image.fromarray(white).save("/tmp/_cut_white.png")
    try:
        key_out("/tmp/_cut_white.png", "/tmp/_cut_white_out.png")
        raise AssertionError("白底應被擋下")
    except SystemExit as e:
        assert "不是綠幕或洋紅幕" in str(e), e
    # 沒去背的白底卡片,check 要認出來
    Image.fromarray(white).convert("RGBA").save("/tmp/_cut_card.png")
    assert check("/tmp/_cut_card.png")["背景沒去乾淨"], "沒去背的卡片沒被抓到"
    print("demo ok", rep)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    k = sub.add_parser("key", help="平底色原圖 -> 透明 PNG")
    k.add_argument("src")
    k.add_argument("-o", "--out")
    k.add_argument("--key", default="auto", help="auto | green | magenta | #RRGGBB")
    k.add_argument("--fuzz", type=float, default=12.0, help="容差 %%,預設 12")
    k.add_argument("--feather", type=float, default=0.6)
    k.add_argument("--erode", type=int, default=0, help="仍有色邊時設 1")
    k.add_argument("--band", type=int, default=2, help="despill 的邊帶寬度 px,0=整張")

    d = sub.add_parser("despill", help="已去背 PNG 再修一次色邊")
    d.add_argument("src")
    d.add_argument("-o", "--out")
    d.add_argument("--key", required=True)
    d.add_argument("--band", type=int, default=2)

    c = sub.add_parser("check", help="驗收")
    c.add_argument("src")
    c.add_argument("--key")
    c.add_argument("--plate", default="magenta")
    c.add_argument("--band", type=int, default=2)

    sub.add_parser("demo", help="自檢")
    args = ap.parse_args()

    if args.cmd == "demo":
        return demo()
    if args.cmd == "key":
        print(key_out(args.src, args.out or args.src.rsplit(".", 1)[0] + "-cut.png",
                      args.key, args.fuzz, args.feather, args.erode, args.band))
    elif args.cmd == "despill":
        print(despill_only(args.src, args.out or args.src.rsplit(".", 1)[0] + "-fixed.png",
                           args.key, args.band))
    else:
        for k2, v in check(args.src, args.key, args.plate, args.band).items():
            print(f"{k2}: {v}")


if __name__ == "__main__":
    sys.exit(main())
