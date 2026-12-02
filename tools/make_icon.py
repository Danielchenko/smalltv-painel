"""Gera painel.ico / painel.png: o SmallTV amarelo com um medidor na telinha."""
from PIL import Image, ImageDraw, ImageFilter

S = 1024  # desenha grande e reduz (bordas suaves)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def master():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    k = S / 256

    def box(x0, y0, x1, y1):
        return (x0 * k, y0 * k, x1 * k, y1 * k)

    # sombra suave embaixo
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(box(22, 30, 234, 246), radius=60 * k, fill=(0, 0, 0, 120))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(10 * k)))

    # corpo amarelo com degrade vertical
    body = Image.new("RGBA", (S, S))
    top, bottom = (250, 190, 60), (214, 136, 8)
    bd = ImageDraw.Draw(body)
    for y in range(S):
        bd.line((0, y, S, y), fill=lerp(top, bottom, y / S) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box(14, 14, 242, 238), radius=58 * k, fill=255)
    img.paste(body, (0, 0), mask)

    # brilho no topo
    gl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(gl).rounded_rectangle(box(24, 20, 232, 90), radius=50 * k, fill=(255, 255, 255, 55))
    glm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(glm).rounded_rectangle(box(14, 14, 242, 238), radius=58 * k, fill=255)
    gl.putalpha(Image.composite(gl.getchannel("A"), Image.new("L", (S, S), 0), glm))
    img.alpha_composite(gl)

    # tela
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(box(38, 36, 218, 206), radius=34 * k, fill=(8, 10, 16, 255))

    # medidor em anel
    cx, cy, r, w = 128, 108, 50, 20
    ring = box(cx - r, cy - r, cx + r, cy + r)
    d.arc(ring, 0, 360, fill=(42, 48, 66, 255), width=int(w * k))
    d.arc(ring, -90, 150, fill=(80, 220, 130, 255), width=int(w * k))
    d.ellipse(box(cx - 9, cy - 9, cx + 9, cy + 9), fill=(232, 235, 244, 255))

    # barra de progresso
    d.rounded_rectangle(box(62, 178, 194, 190), radius=6 * k, fill=(42, 48, 66, 255))
    d.rounded_rectangle(box(62, 178, 150, 190), radius=6 * k, fill=(79, 157, 255, 255))
    return img


def simple(size):
    """Versao para tamanhos pequenos: so o corpo, a tela e o anel (mais legivel)."""
    img = master()
    d = ImageDraw.Draw(img)
    k = S / 256
    # apaga a barra e o ponto central; engrossa o anel
    d.rounded_rectangle((60 * k, 176 * k, 196 * k, 192 * k), radius=8 * k, fill=(8, 10, 16, 255))
    cx, cy, r, w = 128, 118, 58, 30
    ring = ((cx - r) * k, (cy - r) * k, (cx + r) * k, (cy + r) * k)
    d.ellipse(ring, fill=(8, 10, 16, 255))
    d.arc(ring, 0, 360, fill=(42, 48, 66, 255), width=int(w * k))
    d.arc(ring, -90, 150, fill=(80, 220, 130, 255), width=int(w * k))
    return img


if __name__ == "__main__":
    big = master()
    sizes = [256, 128, 64, 48, 32, 24, 16]
    frames = []
    for s in sizes:
        src = simple(s) if s <= 32 else big
        frames.append(src.resize((s, s), Image.LANCZOS))
    frames[0].save("painel.ico", format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[1:])
    big.resize((256, 256), Image.LANCZOS).save("painel.png")
    # folha de contato para conferir
    sheet = Image.new("RGBA", (256 + 20 + 128 + 20 + 64 + 20 + 48 + 20 + 32 + 20 + 24 + 20 + 16 + 20, 296), (30, 33, 44, 255))
    x = 10
    for s, f in zip(sizes, frames):
        sheet.alpha_composite(f, (x, 20))
        x += s + 20
    # versoes ampliadas dos pequenos (pixelado) para ver como ficam de verdade
    y = 160
    x = 10
    for s, f in zip(sizes, frames):
        if s <= 48:
            z = f.resize((s * 3, s * 3), Image.NEAREST)
            sheet.alpha_composite(z, (x, 150 if s > 24 else 190))
        x += s + 20
    sheet.save("icone_preview.png")
    print("ok")
