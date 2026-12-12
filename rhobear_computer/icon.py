"""The program's picture: the teal arrow on a dark tile; a bright tile while an agent drives. Pure Pillow, so the
Store package's logos can be drawn on any system."""


def tile(n: int, active: bool = False):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((n / 32, n / 32, n - n * 3 / 64, n - n * 3 / 64), radius=n * 14 / 64,
                        fill=(46, 230, 200, 255) if active else (10, 26, 24, 255))
    k = n / 24.0
    pts = [((x - 1) * k, (y + 0.5) * k) for x, y in [(5, 3), (19, 11), (13, 12.6), (10, 19)]]
    d.polygon(pts, fill=(6, 34, 29, 255) if active else (46, 230, 200, 255))
    return img
