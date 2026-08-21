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


def detect_key(rgb):
    """從四角各取 8x8 中位數當背景色。生圖模型不會給你精準的 #00FF00。"""
    h, w = rgb.shape[:2]
    n = max(2, min(8, h // 4, w // 4))
    patches = [rgb[:n, :n], rgb[:n, -n:], rgb[-n:, :n], rgb[-n:, -n:]]
    return np.median(np.concatenate([p.reshape(-1, 3) for p in patches]), axis=0)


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


def key_out(path, out, key="auto", fuzz=12.0, feather=0.6, erode=0, band=2):
    im = Image.open(path).convert("RGBA")
    a = np.array(im, np.float32)
    rgb = a[..., :3]
    k = detect_key(rgb) if key == "auto" else parse_key(key)

    near = np.max(np.abs(rgb - k), axis=-1) <= fuzz * 2.55
    # 從邊界 flood-fill,不是刪掉所有相符像素:眼白、瞳孔反光、同色小物才留得住
    lab, n = ndimage.label(near)
    border = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    bg = np.isin(lab, list(border)) if border else np.zeros(lab.shape, bool)

    alpha = np.where(bg, 0.0, 255.0)
    if erode:
        alpha = np.where(ndimage.binary_erosion(alpha > 0, iterations=erode), alpha, 0.0)
    if feather:
        alpha = ndimage.gaussian_filter(alpha, feather)
        alpha = np.clip((alpha / 255.0 - 0.45) / 0.10, 0, 1) * 255.0  # 羽化後把邊再收硬

    a[..., :3] = despill(rgb, k, edge_band(alpha, band))
    a[..., 3] = alpha
    Image.fromarray(a.round().astype(np.uint8), "RGBA").save(out)
    return out


def despill_only(path, out, key, band=2):
    a = np.array(Image.open(path).convert("RGBA"), np.float32)
    a[..., :3] = despill(a[..., :3], parse_key(key), edge_band(a[..., 3], band))
    Image.fromarray(a.round().astype(np.uint8), "RGBA").save(out)
    return out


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
    # 綠幕上:紅色主體 + 主體內一顆綠點(眼白替身,不可被吃掉)
    img = np.zeros((60, 60, 3), np.uint8)
    img[:] = (0, 255, 0)
    img[15:45, 15:45] = (200, 40, 40)
    img[28:32, 28:32] = (0, 255, 0)
    Image.fromarray(img).save("/tmp/_cut_in.png")
    key_out("/tmp/_cut_in.png", "/tmp/_cut_out.png", key="auto", feather=0, band=2)
    a = np.array(Image.open("/tmp/_cut_out.png"))
    assert a[0, 0, 3] == 0 and a[-1, -1, 3] == 0, "四角應全透明"
    assert a[30, 30, 3] == 255, "主體內的同色小塊被吃掉了(flood-fill 沒生效)"
    assert tuple(a[30, 30, :3]) == (0, 255, 0), "邊帶以外不該動到顏色"
    assert a[30, 20, 3] == 255 and tuple(a[30, 20, :3]) == (200, 40, 40), "主體中心應原封不動"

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

    rep = check("/tmp/_cut_out.png", key="green")
    assert rep["四角全透明"] and rep["殘留色邊 px"] == 0, rep
    assert rep["不透明 px"] == 30 * 30, rep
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
