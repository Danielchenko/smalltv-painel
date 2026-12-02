#!/usr/bin/env python3
"""
Painel no GeekMagic SmallTV (Ultra, ESP8266, tela 240x240) com telas alternando:
  pc        CPU, RAM, disco, rede, temperatura e bateria
  tocando   musica/video em reproducao no PC (Spotify, YouTube no Chrome...); Windows
  gpu       uso, memoria e temperatura da GPU NVIDIA (pulada se nao houver)
  cotacoes  dolar, dolar neozelandes, euro e bitcoin em reais
  relogio   hora grande, data e dia da semana

Gera a imagem no computador e envia ao aparelho pela API HTTP do firmware
original (nao precisa flashear nada).

Uso:
    pip install psutil pillow requests
    python smalltv_monitor.py --ip 192.168.0.50
    python smalltv_monitor.py --preview          # salva preview_<tela>.png, sem aparelho

Opcoes uteis:
    --screens pc,tocando,gpu,cotacoes,relogio   quais telas e em que ordem
    --interval 15     segundos que cada tela fica (nao use menos de ~8)
    --brightness 60   brilho 0-100
"""
import argparse
import collections
import asyncio
import io
import os
import subprocess
import sys
import threading
import time

import psutil
import requests
from PIL import Image, ImageDraw, ImageFont

SIZE = 240
FILENAME = "monitor.jpg"

BG = (12, 14, 20)
PANEL = (26, 30, 42)
TRACK = (46, 52, 70)
TEXT = (235, 238, 245)
MUTED = (130, 138, 158)
GREEN = (80, 220, 130)
YELLOW = (255, 200, 60)
RED = (255, 90, 90)
BLUE = (90, 160, 255)
PURPLE = (180, 130, 255)

FONT_PATHS = [
    "DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
]
FONT_BOLD_PATHS = [
    "DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


CJK_PATHS = ["C:/Windows/Fonts/YuGothB.ttc", "C:/Windows/Fonts/msyhbd.ttc",
             "C:/Windows/Fonts/malgunbd.ttf", "C:/Windows/Fonts/meiryob.ttc",
             "/System/Library/Fonts/PingFang.ttc",
             "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"]


def load_font(paths, size):
    for p in paths:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


F_SM = load_font(FONT_PATHS, 13)
F_MD = load_font(FONT_BOLD_PATHS, 17)
F_LG = load_font(FONT_BOLD_PATHS, 26)
F_XL = load_font(FONT_BOLD_PATHS, 58)
F_GPU = load_font(FONT_BOLD_PATHS, 44)
F_CJK_MD = load_font(CJK_PATHS, 17)
F_CJK_SM = load_font(CJK_PATHS, 13)


def level_color(pct):
    if pct < 60:
        return GREEN
    if pct < 85:
        return YELLOW
    return RED


def fmt_speed(bps):
    """bytes/s -> texto curto."""
    for unit in ("B", "KB", "MB", "GB"):
        if bps < 1024 or unit == "GB":
            return f"{bps:.0f}{unit}" if unit == "B" else f"{bps:.1f}{unit}"
        bps /= 1024


def cpu_temp():
    """Temperatura da CPU em C, ou None (Windows/Mac normalmente nao expoem)."""
    try:
        temps = psutil.sensors_temperatures()
    except (AttributeError, Exception):
        return None
    for key in ("coretemp", "k10temp", "cpu_thermal", "acpitz"):
        if key in temps and temps[key]:
            return temps[key][0].current
    for entries in temps.values():
        if entries:
            return entries[0].current
    return None


DIAS = ["segunda-feira", "terca-feira", "quarta-feira", "quinta-feira",
        "sexta-feira", "sabado", "domingo"]
MESES = ["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]


# ------------------------------------------------------------ blocos visuais
def card(d, x0, y0, x1, y1):
    d.rounded_rectangle((x0, y0, x1, y1), radius=10, fill=PANEL)


def header(d, title, accent=BLUE, extra=None):
    d.rounded_rectangle((10, 7, 13, 25), radius=2, fill=accent)
    d.text((20, 6), title, font=F_MD, fill=TEXT)
    if extra:
        x = 20 + int(d.textlength(title, font=F_MD)) + 10
        d.text((x, 9), extra, font=F_SM, fill=MUTED)
    d.text((SIZE - 10, 8), time.strftime("%H:%M"), font=F_MD, fill=MUTED, anchor="ra")


def draw_bar(d, x, y, w, h, pct, color):
    d.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=TRACK)
    if pct > 0:
        fill_w = max(h, int(w * min(pct, 100) / 100))
        d.rounded_rectangle((x, y, x + fill_w, y + h), radius=h // 2, fill=color)


def draw_ring(img, cx, cy, r, w, pct, color):
    """Anel de progresso suave (desenhado em 4x e reduzido)."""
    S = 4
    box = (r + 2) * 2
    layer = Image.new("RGBA", (box * S, box * S), (0, 0, 0, 0))
    dd = ImageDraw.Draw(layer)
    c, R = box * S // 2, r * S
    bbox = (c - R, c - R, c + R, c + R)
    dd.arc(bbox, 0, 360, fill=TRACK + (255,), width=w * S)
    if pct > 0:
        dd.arc(bbox, -90, -90 + 360 * min(pct, 100) / 100, fill=color + (255,), width=w * S)
    layer = layer.resize((box, box), Image.LANCZOS)
    img.paste(layer, (cx - box // 2, cy - box // 2), layer)


def draw_sparkline(d, x, y, w, h, values, color):
    if len(values) < 2:
        return
    step = w / (values.maxlen - 1)
    offset = values.maxlen - len(values)
    pts = [(x + (offset + i) * step, y + h - (v / 100) * h) for i, v in enumerate(values)]
    d.line(pts, fill=color, width=2, joint="curve")


def triangle(d, cx, cy, size, up, color):
    h = size
    if up:
        pts = [(cx - h, cy + h * 0.6), (cx + h, cy + h * 0.6), (cx, cy - h * 0.8)]
    else:
        pts = [(cx - h, cy - h * 0.6), (cx + h, cy - h * 0.6), (cx, cy + h * 0.8)]
    d.polygon(pts, fill=color)


def ring_card(img, d, x0, y0, x1, y1, title, pct, color, sub):
    card(d, x0, y0, x1, y1)
    d.text((x0 + 10, y0 + 7), title, font=F_SM, fill=MUTED)
    cx = (x0 + x1) // 2
    cy = y0 + 58
    draw_ring(img, cx, cy, 30, 8, pct, color)
    d.text((cx, cy), f"{pct:.0f}%", font=F_MD, fill=TEXT, anchor="mm")
    d.text((cx, y1 - 12), sub, font=F_SM, fill=MUTED, anchor="mm")


# -------------------------------------------------------------------------- PC
def render_pc(state):
    img = Image.new("RGB", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    extra = None
    b = state["battery"]
    if b is not None:
        extra = f"bat {b.percent:.0f}%" + ("+" if b.power_plugged else "")
    header(d, "MEU PC", BLUE, extra)

    cpu, ram = state["cpu"], state["ram"]
    cpu_sub = f"{state['temp']:.0f}°C" if state["temp"] is not None else f"{psutil.cpu_count()} threads"
    ring_card(img, d, 10, 34, 117, 140, "CPU", cpu, level_color(cpu), cpu_sub)
    ring_card(img, d, 123, 34, 230, 140, "RAM", ram, level_color(ram),
              f"{state['ram_used']:.1f}/{state['ram_total']:.0f} GB")

    # Disco
    disk = state["disk"]
    card(d, 10, 146, 230, 176)
    d.text((20, 153), "DISCO", font=F_SM, fill=MUTED)
    draw_bar(d, 78, 156, 100, 10, disk, level_color(disk))
    d.text((220, 153), f"{disk:.0f}%", font=F_SM, fill=TEXT, anchor="ra")

    # Rede
    card(d, 10, 182, 230, 230)
    d.line((120, 192, 120, 220), fill=TRACK, width=1)
    for x, label, key, color, up in ((22, "DOWNLOAD", "down", BLUE, False),
                                     (132, "UPLOAD", "up", PURPLE, True)):
        triangle(d, x + 4, 197, 4, up, color)
        d.text((x + 14, 190), label, font=F_SM, fill=MUTED)
        d.text((x, 205), fmt_speed(state[key]) + "/s", font=F_MD, fill=TEXT)
    return img



# -------------------------------------------------------------------------- GPU
def read_gpu():
    """Le a GPU NVIDIA via nvidia-smi. Retorna dict ou None se nao houver."""
    try:
        flags = 0x08000000 if os.name == "nt" else 0  # sem janela no Windows
        out = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, creationflags=flags,
        ).stdout.strip().splitlines()[0]
        name, util, mem_used, mem_total, temp = [p.strip() for p in out.split(",")]
        return {"name": name, "util": float(util), "mem_used": float(mem_used),
                "mem_total": float(mem_total), "temp": float(temp)}
    except Exception:
        return None



def render_gpu(state):
    g = state["gpu"]
    img = Image.new("RGB", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    name = g["name"].replace("NVIDIA ", "").replace("GeForce ", "")
    header(d, "GPU", GREEN, name)

    ring_card(img, d, 10, 34, 117, 140, "USO", g["util"], level_color(g["util"]), "núcleo")

    # Temperatura
    card(d, 123, 34, 230, 84)
    d.text((133, 41), "TEMP", font=F_SM, fill=MUTED)
    d.text((133, 56), f"{g['temp']:.0f}°C", font=F_LG, fill=level_color(g["temp"] - 20))

    # VRAM
    mem_pct = g["mem_used"] / g["mem_total"] * 100
    card(d, 123, 90, 230, 140)
    d.text((133, 97), "VRAM", font=F_SM, fill=MUTED)
    d.text((220, 97), f"{mem_pct:.0f}%", font=F_SM, fill=TEXT, anchor="ra")
    d.text((133, 112), f"{g['mem_used']/1024:.1f}/{g['mem_total']/1024:.0f} GB",
           font=F_SM, fill=TEXT)
    draw_bar(d, 133, 130, 87, 5, mem_pct, level_color(mem_pct))

    # Historico
    card(d, 10, 146, 230, 230)
    d.text((20, 153), "HISTORICO DE USO", font=F_SM, fill=MUTED)
    for gy in (190, 210):
        d.line((20, gy, 220, gy), fill=TRACK, width=1)
    draw_sparkline(d, 20, 172, 200, 48, state["gpu_hist"], level_color(g["util"]))
    return img




# ---------------------------------------------------------------- Tocando agora
def _clean_app(aumid):
    """'Spotify.exe' / 'Chrome' / 'MSEdge' -> nome curto legivel."""
    name = (aumid or "").split("!")[0].split("\\")[-1].split("_")[0]
    name = name.replace(".exe", "").replace(".EXE", "")
    return {"msedge": "Edge", "chrome": "Chrome", "firefox": "Firefox"}.get(name.lower(), name)


async def _read_media_async():
    from winrt.windows.media.control import \
        GlobalSystemMediaTransportControlsSessionManager as MediaManager
    mgr = await MediaManager.request_async()
    sess = mgr.get_current_session()
    if sess is None:
        return None
    props = await sess.try_get_media_properties_async()
    status = int(sess.get_playback_info().playback_status)  # 4 = tocando, 5 = pausado
    if status not in (4, 5) or not props.title:
        return None

    position = duration = None
    try:
        tl = sess.get_timeline_properties()
        duration = (tl.end_time - tl.start_time).total_seconds()
        position = tl.position.total_seconds()
        if status == 4:  # a posicao reportada e a da ultima atualizacao: avanca ate agora
            from datetime import datetime, timezone
            position += (datetime.now(timezone.utc) - tl.last_updated_time).total_seconds()
        if duration <= 0:
            duration = position = None
        else:
            position = max(0, min(position, duration))
    except Exception:
        position = duration = None

    art = None
    try:
        from winrt.windows.storage.streams import DataReader
        if props.thumbnail:
            stream = await props.thumbnail.open_read_async()
            size = int(stream.size)
            try:
                reader = DataReader(stream)
            except TypeError:
                reader = DataReader(stream.get_input_stream_at(0))
            await reader.load_async(size)
            data = bytearray(size)
            reader.read_bytes(data)
            art = Image.open(io.BytesIO(bytes(data))).convert("RGB")
    except Exception:
        art = None

    return {"title": props.title, "artist": props.artist or props.album_artist or "",
            "album": props.album_title or "", "app": _clean_app(sess.source_app_user_model_id),
            "playing": status == 4, "position": position, "duration": duration, "art": art}


_media_warned = False


def read_media():
    """O que esta tocando no Windows (SMTC). None se nada toca ou se nao for Windows."""
    global _media_warned
    if os.name != "nt":
        return None
    try:
        return asyncio.run(_read_media_async())
    except ImportError:
        if not _media_warned:
            _media_warned = True
            print("Tela 'tocando' desativada: instale  pip install winrt-runtime "
                  "winrt-Windows.Media.Control winrt-Windows.Foundation "
                  "winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams",
                  file=sys.stderr)
        return None
    except Exception:
        return None


def fit_text(d, text, width, max_lines, sm=False):
    """Quebra o texto em ate max_lines linhas que cabem em width; reticencias se passar."""
    cjk = any(ord(c) > 0x2E80 for c in text)
    font = (F_CJK_SM if sm else F_CJK_MD) if cjk else (F_SM if sm else F_MD)
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if d.textlength(trial, font=font) <= width:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        cur = word
        while d.textlength(cur, font=font) > width:  # palavra enorme / CJK sem espacos
            k = len(cur)
            while k > 1 and d.textlength(cur[:k], font=font) > width:
                k -= 1
            lines.append(cur[:k])
            cur = cur[k:]
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and d.textlength(last + "...", font=font) > width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "..."
    return lines, font


def fmt_clock(sec):
    sec = int(sec)
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def render_tocando(state):
    m = state["media"]
    img = Image.new("RGB", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    header(d, "TOCANDO", PURPLE)

    # Capa (ou icone de musica)
    ax, ay, asz = 10, 34, 100
    if m["art"] is not None:
        art = m["art"]
        side = min(art.size)
        art = art.crop(((art.width - side) // 2, (art.height - side) // 2,
                        (art.width + side) // 2, (art.height + side) // 2)).resize((asz, asz), Image.LANCZOS)
        mask = Image.new("L", (asz, asz), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, asz - 1, asz - 1), radius=12, fill=255)
        img.paste(art, (ax, ay), mask)
    else:
        card(d, ax, ay, ax + asz, ay + asz)
        d.ellipse((ax + 30, ay + 58, ax + 52, ay + 76), fill=PURPLE)       # nota musical
        d.rectangle((ax + 48, ay + 24, ax + 52, ay + 66), fill=PURPLE)
        d.polygon([(ax + 52, ay + 24), (ax + 72, ay + 32), (ax + 52, ay + 42)], fill=PURPLE)

    # Estado + tempo (a direita da capa)
    color = GREEN if m["playing"] else YELLOW
    if m["playing"]:
        d.polygon([(124, 42), (124, 60), (140, 51)], fill=color)
    else:
        d.rectangle((124, 42, 130, 60), fill=color)
        d.rectangle((135, 42, 141, 60), fill=color)
    d.text((150, 42), "Tocando" if m["playing"] else "Pausado", font=F_MD, fill=color)
    if m["app"]:
        d.text((124, 64), m["app"], font=F_SM, fill=MUTED)
    if m["duration"]:
        d.text((124, 84), fmt_clock(m["position"]), font=F_LG, fill=TEXT)
        d.text((124, 114), "de " + fmt_clock(m["duration"]), font=F_SM, fill=MUTED)
    elif m["album"]:
        lines, font = fit_text(d, m["album"], 104, 3, sm=True)
        for i, line in enumerate(lines):
            d.text((124, 86 + i * 18), line, font=font, fill=MUTED)

    # Titulo (ate 2 linhas) e artista
    lines, font = fit_text(d, m["title"], 220, 2)
    y = 144
    for line in lines:
        d.text((10, y), line, font=font, fill=TEXT)
        y += 22
    if m["artist"]:
        alines, afont = fit_text(d, m["artist"], 220, 1, sm=True)
        d.text((10, 192), alines[0], font=afont, fill=MUTED)

    # Barra de progresso
    if m["duration"]:
        draw_bar(d, 10, 220, 220, 8, m["position"] / m["duration"] * 100, color)
    return img


# -------------------------------------------------------------------- Cotacoes
PAIRS = [("USD-BRL", "Dolar", "USDBRL", 2), ("NZD-BRL", "Dolar neozelandes", "NZDBRL", 2),
         ("EUR-BRL", "Euro", "EURBRL", 2), ("BTC-BRL", "Bitcoin", "BTCBRL", 0)]


def fetch_one(pair, key):
    """(valor, variacao%) de um par na AwesomeAPI (cache de 1 min no servidor)."""
    r = requests.get(f"https://economia.awesomeapi.com.br/json/last/{pair}", timeout=8)
    r.raise_for_status()
    item = r.json()[key]
    return float(item["bid"]), float(item["pctChange"])


def fetch_nzd_fallback():
    """Plano B para o dolar neozelandes: taxas diarias do open.er-api.com (sem variacao)."""
    r = requests.get("https://open.er-api.com/v6/latest/USD", timeout=8)
    r.raise_for_status()
    rates = r.json()["rates"]
    return rates["BRL"] / rates["NZD"], None


def fetch_quotes():
    """Cotacoes em reais. Cada par e buscado separadamente; os que falham ficam None."""
    out = {}
    for pair, _, key, _ in PAIRS:
        try:
            out[key] = fetch_one(pair, key)
        except Exception:
            out[key] = None
            if key == "NZDBRL":
                try:
                    out[key] = fetch_nzd_fallback()
                except Exception:
                    pass
    return out if any(out.values()) else None


def fmt_brl(v, decimals):
    s = f"{v:,.{decimals}f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def render_cotacoes(state):
    q = state["quotes"]
    img = Image.new("RGB", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    header(d, "COTACOES", YELLOW)
    if not q:
        d.text((SIZE // 2, 125), "sem dados", font=F_MD, fill=MUTED, anchor="mm")
        return img
    y = 34
    for _, label, key, dec in PAIRS:
        card(d, 10, y, 230, y + 46)
        item = q.get(key)
        pct = item[1] if item else None
        stripe = MUTED if pct is None else (GREEN if pct >= 0 else RED)
        d.rounded_rectangle((10, y, 14, y + 46), radius=2, fill=stripe)
        d.text((22, y + 5), label, font=F_SM, fill=MUTED)
        if item:
            d.text((22, y + 18), fmt_brl(item[0], dec), font=F_LG, fill=TEXT)
            if pct is not None:
                color = GREEN if pct >= 0 else RED
                txt = f"{abs(pct):.2f}%".replace(".", ",")
                d.text((222, y + 5), txt, font=F_SM, fill=color, anchor="ra")
                tw = int(d.textlength(txt, font=F_SM))
                triangle(d, 222 - tw - 8, y + 13, 4, pct >= 0, color)
        else:
            d.text((22, y + 20), "indisponivel", font=F_MD, fill=MUTED)
        y += 50
    return img


# ---------------------------------------------------------------------- Relogio
def render_relogio(state):
    img = Image.new("RGB", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    now = time.localtime()
    d.text((SIZE // 2, 58), time.strftime("%H:%M", now), font=F_XL, fill=TEXT, anchor="mm")

    card(d, 10, 104, 230, 172)
    d.text((SIZE // 2, 128), DIAS[now.tm_wday].capitalize(), font=F_LG, fill=YELLOW, anchor="mm")
    d.text((SIZE // 2, 155), f"{now.tm_mday} de {MESES[now.tm_mon - 1]} de {now.tm_year}",
           font=F_SM, fill=MUTED, anchor="mm")

    secs = now.tm_hour * 3600 + now.tm_min * 60 + now.tm_sec
    pct = secs / 86400 * 100
    card(d, 10, 180, 230, 230)
    d.text((20, 188), "DIA", font=F_SM, fill=MUTED)
    d.text((220, 188), f"{pct:.0f}% concluido", font=F_SM, fill=TEXT, anchor="ra")
    draw_bar(d, 20, 210, 200, 10, pct, BLUE)
    return img


RENDERERS = {"pc": render_pc, "tocando": render_tocando, "gpu": render_gpu,
             "cotacoes": render_cotacoes, "relogio": render_relogio}


class Sampler:
    def __init__(self, want_media=False):
        self.want_media = want_media
        self.cpu_hist = collections.deque(maxlen=30)
        self.gpu_hist = collections.deque(maxlen=30)
        self.quotes = None
        self.quotes_at = 0.0
        net = psutil.net_io_counters()
        self.last_net = (net.bytes_recv, net.bytes_sent, time.time())
        psutil.cpu_percent(None)  # primeira chamada descartavel

    def sample(self):
        cpu = psutil.cpu_percent(interval=None)
        self.cpu_hist.append(cpu)
        vm = psutil.virtual_memory()
        net = psutil.net_io_counters()
        now = time.time()
        dt = max(now - self.last_net[2], 0.001)
        down = (net.bytes_recv - self.last_net[0]) / dt
        up = (net.bytes_sent - self.last_net[1]) / dt
        self.last_net = (net.bytes_recv, net.bytes_sent, now)
        gpu = read_gpu()
        if gpu:
            self.gpu_hist.append(gpu["util"])
        if time.time() - self.quotes_at > 60:  # cotacoes: no maximo 1x por minuto
            self.quotes_at = time.time()
            self.quotes = fetch_quotes() or self.quotes
        root = os.path.abspath(os.sep)
        try:
            battery = psutil.sensors_battery()
        except Exception:
            battery = None
        return {
            "cpu": cpu,
            "cpu_hist": self.cpu_hist,
            "gpu": gpu,
            "media": read_media() if self.want_media else None,
            "gpu_hist": self.gpu_hist,
            "quotes": self.quotes,
            "ram": vm.percent,
            "ram_used": vm.used / 1024**3,
            "ram_total": vm.total / 1024**3,
            "disk": psutil.disk_usage(root).percent,
            "down": down,
            "up": up,
            "temp": cpu_temp(),
            "battery": battery,
        }


class SmallTV:
    def __init__(self, ip):
        self.base = f"http://{ip}"
        self.session = requests.Session()

    def get(self, path):
        return self.session.get(self.base + path, timeout=30)

    def setup(self, brightness):
        self.get("/set?theme=3")  # modo album de fotos (Ultra)
        time.sleep(0.3)
        self.get(f"/set?brt={brightness}")
        time.sleep(0.3)
        self.get("/set?i_i=5&autoplay=0")  # sem slideshow: so a nossa imagem
        time.sleep(0.3)

    def set_brightness(self, value):
        self.get(f"/set?brt={int(value)}")

    def show(self, img):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
        buf.seek(0)
        try:
            self.session.post(
                f"{self.base}/doUpload?dir=/image/",
                files={"file": (FILENAME, buf, "image/jpeg")},
                timeout=30,
            )
        except requests.exceptions.RequestException as e:
            # O firmware as vezes responde com cabecalhos duplicados, mas o
            # upload funciona; so relata erros de conexao de verdade.
            if "Content-Length" not in str(e) and "Data after" not in str(e):
                raise
        time.sleep(0.3)
        self.get(f"/set?img=/image//{FILENAME}")


def run_loop(ip, get_cfg, stop, log=print, on_frame=None):
    """Laco principal. get_cfg() devolve {'screens': [...], 'interval': s, 'brightness': 0-100};
    e relido a cada volta, entao telas, intervalo e brilho podem mudar com o programa rodando."""
    sampler = Sampler()
    tv = SmallTV(ip)
    configured = False
    last_brt = None
    i = skipped = 0
    while not stop.is_set():
        cfg = get_cfg()
        screens = list(cfg["screens"])
        interval = max(float(cfg["interval"]), 8)
        if not screens:
            log("Nenhuma tela ativa: adicione pelo menos uma.")
            stop.wait(interval)
            continue
        try:
            if not configured:
                tv.setup(cfg["brightness"])
                configured, last_brt = True, cfg["brightness"]
                log(f"Conectado a {ip}")
            elif cfg["brightness"] != last_brt:
                tv.set_brightness(cfg["brightness"])
                last_brt = cfg["brightness"]
            sampler.want_media = "tocando" in screens
            state = sampler.sample()
            name = screens[i % len(screens)]
            i += 1
            # telas sem dados (sem GPU NVIDIA, nada tocando, sem internet) sao puladas
            needs = {"gpu": "gpu", "cotacoes": "quotes", "tocando": "media"}.get(name)
            if needs and not state[needs]:
                skipped += 1
                if skipped < len(screens):
                    continue
                skipped = 0  # deu a volta sem nada novo: espera antes de tentar de novo
                log("Nenhuma tela com dados no momento.")
            else:
                skipped = 0
                img = RENDERERS[name](state)
                tv.show(img)
                if on_frame:
                    on_frame(name, img)
        except requests.exceptions.RequestException as e:
            configured = False  # refaz a configuracao quando o aparelho voltar
            log(f"Sem conexao com o aparelho ({type(e).__name__}). Tentando de novo...")
        except Exception as e:  # nao deixa o laco morrer por um erro isolado
            log(f"Erro: {e}")
        stop.wait(interval)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ip", help="IP do SmallTV na rede")
    ap.add_argument("--screens", default="pc,tocando,gpu,cotacoes,relogio",
                    help="telas, separadas por virgula (padrao: pc,tocando,gpu,cotacoes,relogio)")
    ap.add_argument("--interval", type=float, default=15,
                    help="segundos que cada tela fica (padrao 15, minimo 8)")
    ap.add_argument("--brightness", type=int, default=60)
    ap.add_argument("--preview", action="store_true",
                    help="salva preview_<tela>.png e sai (nao usa o aparelho)")
    args = ap.parse_args()

    screens = [s.strip() for s in args.screens.split(",") if s.strip()]
    unknown = [s for s in screens if s not in RENDERERS]
    if unknown:
        ap.error(f"tela(s) desconhecida(s): {', '.join(unknown)}. "
                 f"Opcoes: {', '.join(RENDERERS)}")

    sampler = Sampler(want_media="tocando" in screens)  # so usado na previa

    if args.preview:
        for _ in range(12):  # enche os graficos
            time.sleep(0.25)
            state = sampler.sample()
        if not state["gpu"]:  # dados de exemplo so para a previa
            state["gpu"] = {"name": "NVIDIA GeForce RTX 3060", "util": 47.0,
                            "mem_used": 4300.0, "mem_total": 12288.0, "temp": 61.0}
            state["gpu_hist"] = collections.deque([20, 35, 60, 80, 55, 47, 50, 44, 47], maxlen=30)
        if not state["media"]:
            demo = Image.new("RGB", (300, 300))
            dd = ImageDraw.Draw(demo)
            for yy in range(300):
                dd.line((0, yy, 300, yy), fill=(40 + yy // 3, 60, 160 - yy // 3))
            dd.ellipse((70, 70, 230, 230), outline=(255, 255, 255), width=10)
            state["media"] = {"title": "Como funciona um display ESP8266 - Projeto completo",
                              "artist": "Canal do Maker", "album": "", "app": "Chrome",
                              "playing": True, "position": 83.0, "duration": 245.0, "art": demo}
        if not state["quotes"]:
            state["quotes"] = {"USDBRL": (5.42, 0.31), "EURBRL": (6.31, -0.12),
                               "BTCBRL": (520123.0, 1.87),
                               "NZDBRL": (3.15, -0.40)}
        for name in screens:
            RENDERERS[name](state).save(f"preview_{name}.png")
            print(f"preview_{name}.png salvo")
        return

    if not args.ip:
        ap.error("informe --ip (ou use --preview)")

    print(f"Conectando em {args.ip} ... telas: {', '.join(screens)} (Ctrl+C para parar)")
    cfg = {"screens": screens, "interval": args.interval, "brightness": args.brightness}
    run_loop(args.ip, lambda: cfg, threading.Event(), log=print)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
