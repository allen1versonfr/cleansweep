"""Builds a sample library for the tests: photos with EXIF, copies, look-alikes, near-misses and videos."""

import shutil
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw


def photo(seed: int) -> Image.Image:
    base = np.random.default_rng(seed).integers(0, 255, (12, 16, 3)).astype(np.uint8)
    return Image.fromarray(base).resize((1600, 1200), Image.BICUBIC)


def scene(seed: int, w: int = 1800, h: int = 1200, grain: int = 12) -> Image.Image:
    """A photo with real detail (shapes, edges, grain), as crops are found by their corners."""
    r = np.random.default_rng(seed)
    img = Image.fromarray(r.integers(0, 255, (10, 15, 3)).astype(np.uint8)).resize((w, h), Image.BICUBIC)
    d = ImageDraw.Draw(img)
    for _ in range(100):
        x, y, s = int(r.integers(0, w)), int(r.integers(0, h)), int(r.integers(12, 90))
        c = tuple(int(v) for v in r.integers(0, 255, 3))
        k = int(r.integers(0, 3))
        if k == 0:
            d.rectangle((x, y, x + s, y + s * 0.7), fill=c)
        elif k == 1:
            d.ellipse((x, y, x + s, y + s), fill=c, outline=(0, 0, 0))
        else:
            d.line((x, y, x + s * 2, y + s), fill=c, width=4)
    noisy = np.asarray(img).astype(np.int16) + r.integers(-grain, grain + 1, (h, w, 1))
    return Image.fromarray(np.clip(noisy, 0, 255).astype(np.uint8))


def frames(seed: int, n: int = 60, size=(320, 240)):
    """A moving scene: a fixed background (same for every seed) with a few objects moving around."""
    w, h = size
    bg = cv2.resize(np.random.default_rng(99).integers(40, 200, (6, 8, 3)).astype(np.uint8), (w, h),
                    interpolation=cv2.INTER_CUBIC)
    r = np.random.default_rng(seed)
    objs = [(r.uniform(0, w), r.uniform(0, h), r.uniform(-6, 6), r.uniform(-6, 6), int(r.integers(20, 50)),
             tuple(int(c) for c in r.integers(0, 255, 3))) for _ in range(4)]
    for i in range(n):
        f = bg.copy()
        for x, y, vx, vy, rad, col in objs:
            cv2.circle(f, (int((x + vx * i) % w), int((y + vy * i) % h)), rad, col, -1)
        yield f


def street(seed: int, n: int = 60, size=(480, 360)):
    """Like frames(), over a detailed background (same for every seed), so cropped copies have corners to find."""
    w, h = size
    bg = cv2.cvtColor(np.asarray(scene(98, w, h, grain=4)), cv2.COLOR_RGB2BGR)
    r = np.random.default_rng(seed)
    objs = [(r.uniform(0, w), r.uniform(0, h), r.uniform(-7, 7), r.uniform(-7, 7), int(r.integers(25, 60)),
             tuple(int(c) for c in r.integers(0, 255, 3))) for _ in range(5)]
    for i in range(n):
        f = bg.copy()
        for x, y, vx, vy, rad, col in objs:
            cv2.circle(f, (int((x + vx * i) % w), int((y + vy * i) % h)), rad, col, -1)
        yield f


def write(path: Path, imgs, fps=10, size=None, letterbox=0, mirror=False, rotate=0, crop=None):
    imgs = [np.ascontiguousarray(np.rot90(f if crop is None else f[crop[1]:crop[3], crop[0]:crop[2]], rotate))
            for f in imgs]
    h, w = imgs[0].shape[:2]
    if size:
        w, h = size
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w + 2 * letterbox, h))
    for f in imgs:
        f = cv2.resize(f, (w, h)) if size else f
        if mirror:
            f = f[:, ::-1]
        if letterbox:
            f = cv2.copyMakeBorder(f, 0, 0, letterbox, letterbox, cv2.BORDER_CONSTANT, value=0)
        out.write(np.ascontiguousarray(f))
    out.release()


def build(root: Path) -> Path:
    shutil.rmtree(root, ignore_errors=True)
    old, new = root / "2019 trip", root / "2024 backup"
    old.mkdir(parents=True)
    time.sleep(0.1)
    (new / "nested").mkdir(parents=True)

    a = photo(1)
    exif = Image.Exif()
    exif[271], exif[272] = "Canon", "Canon EOS 80D"
    exif.get_ifd(0x8769)[36867] = "2019:07:04 15:30:00"
    a.save(old / "beach.jpg", quality=92, exif=exif)
    shutil.copy2(old / "beach.jpg", old / "beach (1).jpg")                  # identical, same folder
    shutil.copy2(old / "beach.jpg", new / "nested" / "IMG_0001.jpg")        # identical, other folder
    a.resize((800, 600), Image.LANCZOS).save(new / "beach_small.jpg", quality=75)  # look-alike
    for folder, name, text in ((old, "meme1.png", "HELLO WORLD THIS IS A CAPTION"),
                               (new, "meme2.png", "something else entirely here")):
        m = photo(7)
        d = ImageDraw.Draw(m)
        d.rectangle((0, 1000, 1600, 1200), fill="white")
        d.text((40, 1040), text, fill="black", font_size=110)
        m.save(folder / name)                                                # same template: not a match
    # Harder look-alikes of one photo, each the way people really end up with copies.
    b = photo(11)
    b.save(old / "sunset.jpg", quality=92)
    b.transpose(Image.Transpose.ROTATE_90).save(new / "sunset_rotated.jpg", quality=88)       # rotated in an editor
    b.transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(new / "sunset_selfie.jpg", quality=88)  # mirrored
    framed = Image.new("RGB", (1800, 1400), "white")
    framed.paste(b, (100, 100))
    framed.save(new / "sunset_framed.jpg", quality=88)                                       # white frame added
    bars = Image.new("RGB", (1600, 1800), "black")
    bars.paste(b, (0, 300))
    bars.save(new / "sunset_screenshot.png")                                                 # phone screenshot bars
    np_b = np.asarray(b, dtype=np.float32)
    Image.fromarray(np.clip(np_b * 1.25 + 20, 0, 255).astype(np.uint8)).save(new / "sunset_bright.jpg", quality=90)
    b.save(new / "sunset_resaved.png")                                                       # same pixels, new file
    # Burst shots: the same scene with the subject moved. Must not match.
    for n, x in ((1, 300), (2, 900)):
        shot = photo(21)
        ImageDraw.Draw(shot).ellipse((x, 400, x + 380, 780), fill=(240, 30, 30))
        shot.save((old if n == 1 else new) / f"burst_{n}.jpg", quality=92)
    # Crops of one photo, and photos that share part of a picture without being a crop.
    o = scene(31)
    shot = Image.Exif()
    shot.get_ifd(0x8769)[36867] = "2021:05:02 18:41:07"  # crops from a gallery app keep the date taken
    o.save(old / "harbour.jpg", quality=92, exif=shot)
    o.crop((270, 180, 1530, 1020)).resize((2400, 1600)).save(new / "harbour_crop.jpg", quality=88)  # 70%, enlarged
    o.crop((300, 0, 1500, 1200)).save(new / "harbour_square.jpg", quality=88)            # square crop
    o.crop((450, 200, 1650, 1000)).resize((480, 320)).save(new / "harbour_small.jpg", quality=70)  # cut and shrunk
    o.crop((1100, 700, 1460, 940)).save(new / "harbour_detail.jpg", quality=88, exif=shot)  # 4% of the photo
    o.crop((200, 150, 452, 318)).resize((210, 140)).save(new / "harbour_tiny.jpg", quality=85, exif=shot)  # 2%
    o2 = scene(36)                                                                         # taken the same second,
    o2.save(new / "harbour_next.jpg", quality=92, exif=shot)                               # different photo
    # Copies that each cut a different area, and a copy with a username watermark in the corner.
    lake = scene(37)
    lake.crop((0, 0, 1700, 1140)).save(old / "lake_a.jpg", quality=90)
    lake.crop((90, 60, 1800, 1200)).convert("L").convert("RGB").save(new / "lake_b.jpg", quality=85)  # also B&W
    park = scene(38)
    park.save(old / "park.jpg", quality=92)
    marked = park.resize((900, 600))
    ImageDraw.Draw(marked).text((640, 560), "@someone.page", fill="white", font_size=26)
    marked.save(new / "park_marked.jpg", quality=85)
    stuck = park.copy()
    ImageDraw.Draw(stuck).rectangle((700, 450, 1100, 750), fill=(30, 200, 40))  # a sticker in the middle
    stuck.save(new / "park_sticker.jpg", quality=90)
    pano = scene(32, 2700, 1200)
    pano.crop((0, 0, 1800, 1200)).save(old / "pano_left.jpg", quality=90)                # overlapping halves of a
    pano.crop((900, 0, 2700, 1200)).save(new / "pano_right.jpg", quality=90)             # panorama: not a crop
    logo = scene(33, 300, 220)
    for n, seed in ((1, 34), (2, 35)):
        im = scene(seed)
        im.paste(logo, (1400, 900))                                                       # same logo, different photos
        im.save((old if n == 1 else new) / f"logo_{n}.jpg", quality=90)
    shutil.copy2(old / "beach.jpg", root / "beach_loose.jpg")              # loose in the main folder
    Image.new("RGB", (500, 500), "black").save(old / "blank1.png")
    Image.new("RGB", (400, 400), "black").save(new / "blank2.png")          # blank: not a match

    clip = list(frames(1))
    write(old / "clip.mp4", clip)
    shutil.copy2(old / "clip.mp4", new / "clip.mp4")                        # identical
    write(new / "clip_small.mp4", clip, size=(160, 120))                    # re-encoded smaller
    write(new / "clip_letterbox.mp4", clip, letterbox=40)                   # black bars added
    write(new / "clip_trim.mp4", clip[15:50])                               # trimmed
    write(new / "clip_mirror.mp4", clip, mirror=True)                       # mirrored
    write(new / "clip_sideways.mp4", clip, rotate=1)                        # saved sideways (90 degrees)
    write(new / "clip_upside.mp4", clip, rotate=2)                          # upside down
    write(new / "other_take.mp4", frames(2))                                # same room, different video
    walk = list(street(1))
    write(old / "street.mp4", walk)
    write(new / "street_zoom.mp4", walk, crop=(96, 72, 384, 288), size=(640, 480))   # zoomed in, saved bigger
    write(new / "street_vertical.mp4", walk, crop=(140, 0, 342, 360))                # cut to 9:16 for phones
    write(new / "street_other_vertical.mp4", street(2), crop=(140, 0, 342, 360))     # another take, cut the same
    write(new / "\u00e9t\u00e9 vid\u00e9o.mp4", frames(3))                   # non-ASCII name, no match
    shutil.copy2(new / "\u00e9t\u00e9 vid\u00e9o.mp4", old / "\u00e9t\u00e9 copy.mp4")
    return root


if __name__ == "__main__":
    import sys
    print(build(Path(sys.argv[1])))
