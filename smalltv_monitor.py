#!/usr/bin/env python3
"""
Painel no GeekMagic SmallTV (Ultra, ESP8266, tela 240x240) com telas alternando:
  pc        CPU, RAM, disco, rede, temperatura e bateria
  tocando   musica/video em reproducao no PC (Spotify, YouTube no Chrome...); Windows
  gpu       uso, memoria e temperatura da GPU NVIDIA (pulada se nao houver)
  cotacoes  dolar, dolar neozelandes, euro e bitcoin em reais
  relogio   hora grande, data e dia da semana
  internet  ping do Google e do roteador; vira alerta se a conexao cair
  uso       tempo ligado e tempo de uso por dia (ultimos 7 dias)
  pomodoro  foco/pausa com contagem; controlado pelos botoes do painel
  fotos     suas imagens, convertidas para 240x240 (adicione pela janela do painel)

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
import concurrent.futures
import asyncio
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

import psutil
import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageSequence

SIZE = 240
MIN_INTERVAL = 8  # segundos entre envios (protege a memoria flash do aparelho)
FILENAME = "monitor.jpg"
GIF_FILENAME = "monitor.gif"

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
F_22 = load_font(FONT_BOLD_PATHS, 22)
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




# ============================================================ dados e estado
def data_dir():
    """Pasta onde o programa guarda o que precisa lembrar (config, uso diario)."""
    appdata = os.environ.get("APPDATA")
    path = os.path.join(appdata, "SmallTV") if appdata else os.path.join(os.path.expanduser("~"), ".smalltv")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


WAKE = threading.Event()  # acorda o laco na hora (ex.: botao do Pomodoro)


# ---------------------------------------------------------------- Internet e ping
def tcp_latency(host, port, timeout=1.5):
    """Tempo (ms) para abrir uma conexao TCP; 'recusada' tambem conta (o host respondeu)."""
    t = time.perf_counter()
    try:
        socket.create_connection((host, port), timeout=timeout).close()
    except ConnectionRefusedError:
        pass
    except OSError:
        return None
    return (time.perf_counter() - t) * 1000


def best_latency(host, ports, samples=3):
    vals = []
    for port in ports:
        vals = [v for v in (tcp_latency(host, port) for _ in range(samples)) if v is not None]
        if vals:
            return sorted(vals)[len(vals) // 2]
    return None


def find_gateway():
    """IP do roteador (gateway padrao) ou None."""
    try:
        if os.name == "nt":
            out = subprocess.run(["route", "print", "-4", "0.0.0.0"], capture_output=True,
                                 text=True, timeout=5, creationflags=0x08000000).stdout
            m = re.search(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", out, re.M)
        else:
            out = subprocess.run(["ip", "route", "show", "default"], capture_output=True,
                                 text=True, timeout=5).stdout
            m = re.search(r"default via (\d+\.\d+\.\d+\.\d+)", out)
        return m.group(1) if m else None
    except Exception:
        return None


class InternetMonitor:
    def __init__(self):
        self.hist = collections.deque(maxlen=30)  # latencia do Google (ms) ou None
        self.gateway = None
        self.gateway_at = 0.0
        self.down_since = None
        self.last_outage = None  # (inicio, fim)
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=3)

    def check(self):
        if time.time() - self.gateway_at > 300:
            self.gateway, self.gateway_at = find_gateway(), time.time()
        f_google = self.pool.submit(best_latency, "8.8.8.8", [53])
        f_backup = self.pool.submit(best_latency, "1.1.1.1", [53], 1)
        f_router = (self.pool.submit(best_latency, self.gateway, [80, 443, 53])
                    if self.gateway else None)
        google, backup = f_google.result(), f_backup.result()
        router = f_router.result() if f_router else None
        online = google is not None or backup is not None
        self.hist.append(google)
        now = time.time()
        if not online and self.down_since is None:
            self.down_since = now
        elif online and self.down_since is not None:
            self.last_outage = (self.down_since, now)
            self.down_since = None
        return {"online": online, "google": google, "router": router, "gateway": self.gateway,
                "hist": self.hist, "down_since": self.down_since, "last_outage": self.last_outage}


# ---------------------------------------------------------------------- Tempo de uso
def idle_seconds():
    """Segundos sem teclado/mouse (so Windows); None se nao for possivel saber."""
    if os.name != "nt":
        return None
    try:
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
        return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000
    except Exception:
        return None


class UsageTracker:
    """Soma o tempo em que voce esta usando o PC (sem ficar parado 5 min), por dia.
    So conta enquanto o painel estiver aberto."""
    IDLE_LIMIT = 300
    CAP = 600  # intervalo maximo contado de uma vez (evita contar o PC dormindo)

    def __init__(self):
        self.path = os.path.join(data_dir(), "usage.json")
        self.days = {}
        try:
            with open(self.path, encoding="utf-8") as f:
                self.days = {k: float(v) for k, v in json.load(f).get("days", {}).items()}
        except Exception:
            pass
        self.last = None
        self.saved_at = time.time()

    def update(self):
        now = time.time()
        if self.last is not None:
            dt = min(now - self.last, self.CAP)
            idle = idle_seconds()
            if dt > 0 and (idle is None or idle < self.IDLE_LIMIT):
                key = time.strftime("%Y-%m-%d")
                self.days[key] = self.days.get(key, 0.0) + dt
        self.last = now
        if now - self.saved_at > 60:
            self.save()

    def save(self):
        self.saved_at = time.time()
        keep = sorted(self.days)[-30:]
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({"days": {k: round(self.days[k]) for k in keep}}, f)
        except OSError:
            pass

    def snapshot(self):
        now = time.time()
        boot = psutil.boot_time()
        lt = time.localtime(now)
        midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        week = []
        for back in range(6, -1, -1):
            t = time.localtime(now - back * 86400)
            week.append((t.tm_wday, self.days.get(time.strftime("%Y-%m-%d", t), 0.0)))
        return {"uptime": now - boot, "today_on": now - max(boot, midnight),
                "today_active": self.days.get(time.strftime("%Y-%m-%d"), 0.0), "week": week}


# --------------------------------------------------------------------------- Pomodoro
class Pomodoro:
    """Foco -> pausa curta, e a cada 4 focos uma pausa longa. Controlado pelos botoes da janela."""
    MODES = ("foco", "pausa", "longa")

    def __init__(self):
        self.lock = threading.RLock()
        self.minutes = {"foco": 25, "pausa": 5, "longa": 15}
        self.mode = "foco"
        self.running = False
        self.remaining = self.minutes["foco"] * 60.0
        self.end_at = 0.0
        self.done = 0  # focos concluidos
        self.event = None  # (texto, quando)

    def configure(self, foco, pausa, longa):
        with self.lock:
            old_total = self._total()
            self.minutes = {"foco": int(foco), "pausa": int(pausa), "longa": int(longa)}
            if not self.running and abs(self.remaining - old_total) < 1:
                self.remaining = self._total()  # fase ainda nao comecou: usa a nova duracao

    def _total(self):
        return self.minutes[self.mode] * 60.0

    def _advance(self, now):
        """Avanca para a proxima fase, aproveitando o tempo que passou do fim."""
        if self.mode == "foco":
            self.done += 1
            self.mode = "longa" if self.done % 4 == 0 else "pausa"
            text = "Foco concluído! Hora da pausa longa." if self.mode == "longa" \
                else "Foco concluído! Hora da pausa."
        else:
            self.mode = "foco"
            text = "Pausa terminou. Hora de focar!"
        self.event = (text, now)
        self.end_at += self._total()
        self.remaining = self.end_at - now

    def _tick(self):
        if self.running:
            now = time.monotonic()
            self.remaining = self.end_at - now
            for _ in range(20):
                if self.remaining > 0:
                    break
                self._advance(now)
            if self.remaining <= 0:  # PC ficou muito tempo parado: recomeca a fase atual
                self.end_at = now + self._total()
                self.remaining = self._total()

    def start(self):
        with self.lock:
            if not self.running:
                self.running = True
                self.end_at = time.monotonic() + self.remaining
        WAKE.set()

    def pause(self):
        with self.lock:
            self._tick()
            self.running = False
        WAKE.set()

    def toggle(self):
        with self.lock:
            running = self.running
        self.pause() if running else self.start()

    def reset(self):
        with self.lock:
            self.mode, self.running, self.done, self.event = "foco", False, 0, None
            self.remaining = self._total()
        WAKE.set()

    def skip(self):
        with self.lock:
            now = time.monotonic()
            was_running = self.running
            self.end_at = now
            self._advance(now)  # encerra a fase atual agora e abre a proxima
            if was_running:
                self.end_at = now + self._total()
            self.remaining = self._total()
            self.running = was_running
        WAKE.set()

    def snapshot(self):
        with self.lock:
            self._tick()
            return {"mode": self.mode, "running": self.running, "remaining": max(0.0, self.remaining),
                    "total": self._total(), "done": self.done, "event": self.event}


POMODORO = Pomodoro()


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


# ------------------------------------------------------------------------- Fotos
PHOTO_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp")


def photos_dir():
    path = os.path.join(data_dir(), "fotos")
    os.makedirs(path, exist_ok=True)
    return path


def list_photos():
    """Caminhos das imagens guardadas, em ordem alfabetica."""
    folder = photos_dir()
    names = sorted((n for n in os.listdir(folder) if n.lower().endswith(PHOTO_EXTS)),
                   key=str.lower)
    return [os.path.join(folder, n) for n in names]


def add_photos(paths):
    """Copia as imagens para a pasta do programa (o original nao e tocado).
    Devolve (adicionadas, ignoradas); arquivos que nao sao imagem validas sao ignorados."""
    folder, added, skipped = photos_dir(), [], []
    for path in paths:
        try:
            with Image.open(path) as im:
                im.verify()
            stem, ext = os.path.splitext(os.path.basename(path))
            dest, n = os.path.join(folder, stem + ext.lower()), 1
            while os.path.exists(dest):  # nome repetido: foto (2), foto (3)...
                n += 1
                dest = os.path.join(folder, f"{stem} ({n}){ext.lower()}")
            shutil.copy2(path, dest)
            added.append(dest)
        except Exception:
            skipped.append(path)
    return added, skipped


def remove_photo(path):
    if os.path.dirname(os.path.abspath(path)) == os.path.abspath(photos_dir()):
        os.remove(path)


def _fit_frame(im, mode):
    """Um quadro qualquer -> 240x240 RGB (fundo preto onde ha transparencia)."""
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
        bg.alpha_composite(im)
        im = bg
    im = im.convert("RGB")
    if mode == "ajustar":
        fitted = ImageOps.contain(im, (SIZE, SIZE), Image.LANCZOS)
        out = Image.new("RGB", (SIZE, SIZE), (0, 0, 0))
        out.paste(fitted, ((SIZE - fitted.width) // 2, (SIZE - fitted.height) // 2))
        return out
    return ImageOps.fit(im, (SIZE, SIZE), Image.LANCZOS)


def load_photo_image(path, mode="preencher"):
    """Abre qualquer imagem e devolve um 240x240 RGB (o 1o quadro, se for animada).
    'preencher' corta o excesso para ocupar a tela toda; 'ajustar' mostra a imagem inteira
    com barras pretas."""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)  # respeita a rotacao das fotos de celular
        return _fit_frame(im, mode)


def is_animated(path):
    try:
        with Image.open(path) as im:
            return getattr(im, "n_frames", 1) > 1
    except Exception:
        return False


GIF_MAX_BYTES = 200_000  # ~1 MB livres no aparelho (ESP8266): GIFs grandes sao recusados/travam
_gif_cache = {}


def load_photo_gif(path, mode="preencher"):
    """GIF/WEBP animado -> bytes de um GIF animado 240x240 (mesmo loop e tempos),
    reduzido (menos quadros, menos cores) ate ficar leve. None se nao for animado."""
    key = (path, os.path.getmtime(path), mode)
    if key in _gif_cache:
        return _gif_cache[key]
    frames, durations = [], []
    with Image.open(path) as im:
        if getattr(im, "n_frames", 1) <= 1:
            return None
        for frame in ImageSequence.Iterator(im):
            durations.append(max(40, int(frame.info.get("duration", 100) or 100)))
            frames.append(_fit_frame(frame.copy(), mode))
    data, step, colors = b"", 1, 256
    for _ in range(24):  # tenta cada vez mais leve
        use = frames[::step]
        durs = [sum(durations[k:k + step]) for k in range(0, len(frames), step)]
        pal = [f.quantize(colors, dither=Image.NONE) for f in use]
        buf = io.BytesIO()
        pal[0].save(buf, "GIF", save_all=True, append_images=pal[1:], duration=durs,
                    loop=0, optimize=True, disposal=1)
        data = buf.getvalue()
        if len(data) <= GIF_MAX_BYTES:
            break
        if colors > 32:
            colors //= 2
        elif step < len(frames):
            step += 1
        else:
            break
    _gif_cache.clear()  # guarda so o ultimo
    _gif_cache[key] = data
    return data


def render_fotos(state):
    f = state["foto"]
    try:
        return load_photo_image(f["path"], f["mode"])
    except Exception:  # arquivo apagado/corrompido
        img = Image.new("RGB", (SIZE, SIZE), BG)
        d = ImageDraw.Draw(img)
        d.text((SIZE // 2, SIZE // 2), "foto indisponível", font=F_MD, fill=MUTED, anchor="mm")
        return img


# ======================================================================== novas telas
def ms_color(ms):
    if ms is None:
        return RED
    return GREEN if ms < 60 else (YELLOW if ms < 150 else RED)


def fmt_dur(sec, short=False):
    sec = int(max(0, sec))
    d, h, m = sec // 86400, sec % 86400 // 3600, sec % 3600 // 60
    if d:
        return f"{d}d {h}h {m:02d}m"
    return f"{h}h {m:02d}m" if h or not short else f"{m}m"


def render_internet(state):
    n = state["internet"]
    online = n["online"]
    img = Image.new("RGB", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    header(d, "INTERNET", GREEN if online else RED)

    # Estado geral
    d.rounded_rectangle((10, 34, 230, 94), radius=10, fill=PANEL if online else (58, 20, 26))
    color = GREEN if online else RED
    d.ellipse((22, 52, 38, 68), fill=color)
    d.text((48, 47), "ONLINE" if online else "SEM INTERNET", font=F_22, fill=color)
    if not online and n["down_since"]:
        sub = f"caiu às {time.strftime('%H:%M', time.localtime(n['down_since']))}"
    elif n["last_outage"]:
        t0, t1 = n["last_outage"]
        sub = f"última queda {time.strftime('%H:%M', time.localtime(t0))} ({fmt_dur(t1 - t0, True)})"
    else:
        sub = "sem quedas desde que abri"
    d.text((22, 76), sub, font=F_SM, fill=MUTED)

    # Latencias
    for x0, x1, label, val in ((10, 117, "GOOGLE", n["google"]), (123, 230, "ROTEADOR", n["router"])):
        card(d, x0, 100, x1, 156)
        d.text((x0 + 10, 107), label, font=F_SM, fill=MUTED)
        if val is None:
            d.text((x0 + 10, 126), "—" if label == "ROTEADOR" and not n["gateway"] else "falhou",
                   font=F_22, fill=RED if label == "GOOGLE" else MUTED)
        else:
            d.text((x0 + 10, 126), f"{val:.0f} ms", font=F_22, fill=ms_color(val))

    # Historico
    card(d, 10, 162, 230, 230)
    fails = sum(1 for v in n["hist"] if v is None)
    d.text((20, 169), "LATÊNCIA", font=F_SM, fill=MUTED)
    d.text((220, 169), f"falhas: {fails}/{len(n['hist'])}", font=F_SM,
           fill=RED if fails else MUTED, anchor="ra")
    vals = collections.deque(((100 if v is None else min(v, 200) / 2) for v in n["hist"]),
                             maxlen=n["hist"].maxlen)
    draw_sparkline(d, 20, 192, 200, 28, vals, color)
    return img


def render_uso(state):
    u = state["uso"]
    img = Image.new("RGB", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    header(d, "TEMPO DE USO", YELLOW)

    card(d, 10, 34, 230, 92)
    d.text((22, 42), "LIGADO HÁ", font=F_SM, fill=MUTED)
    d.text((22, 58), fmt_dur(u["uptime"]), font=F_LG, fill=TEXT)

    for x0, x1, label, val, col in ((10, 117, "HOJE NO PC", u["today_on"], BLUE),
                                    (123, 230, "ATIVO HOJE", u["today_active"], GREEN)):
        card(d, x0, 98, x1, 154)
        d.text((x0 + 10, 105), label, font=F_SM, fill=MUTED)
        d.text((x0 + 10, 126), fmt_dur(val), font=F_22, fill=col)

    # Ultimos 7 dias (tempo ativo)
    card(d, 10, 160, 230, 230)
    d.text((20, 166), "ÚLTIMOS 7 DIAS (ATIVO)", font=F_SM, fill=MUTED)
    week = u["week"]
    top = max(8 * 3600, max(sec for _, sec in week))
    letters = ["S", "T", "Q", "Q", "S", "S", "D"]
    for i, (wd, sec) in enumerate(week):
        x = 24 + i * 29
        h = int(30 * sec / top)
        last = i == len(week) - 1
        d.rounded_rectangle((x, 212 - 30, x + 18, 212), radius=4, fill=TRACK)
        if h > 0:
            d.rounded_rectangle((x, 212 - max(h, 4), x + 18, 212), radius=4,
                                fill=GREEN if last else BLUE)
        d.text((x + 9, 214), letters[wd], font=F_SM, fill=TEXT if last else MUTED, anchor="mt")
    return img


POMO_TITLES = {"foco": "FOCO", "pausa": "PAUSA CURTA", "longa": "PAUSA LONGA"}


def pomo_color(p):
    if p["mode"] != "foco":
        return GREEN
    frac = p["remaining"] / p["total"] if p["total"] else 0
    return BLUE if frac > 0.25 else (YELLOW if frac > 0.10 else RED)


def render_pomodoro(state):
    p = state["pomodoro"]
    color = pomo_color(p)
    img = Image.new("RGB", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    header(d, "POMODORO", (255, 110, 90))

    card(d, 10, 34, 230, 176)
    d.text((22, 44), POMO_TITLES[p["mode"]], font=F_MD, fill=color)
    pill = "rodando" if p["running"] else "pausado"
    d.text((220, 47), pill, font=F_SM, fill=GREEN if p["running"] else YELLOW, anchor="ra")
    d.text((120, 98), fmt_clock(p["remaining"]), font=F_XL, fill=color, anchor="mm")
    frac = 1 - (p["remaining"] / p["total"] if p["total"] else 0)
    draw_bar(d, 22, 142, 196, 10, frac * 100, color)
    d.text((22, 158), f"de {fmt_clock(p['total'])}", font=F_SM, fill=MUTED)

    card(d, 10, 182, 230, 230)
    ev = p["event"]
    if ev and time.monotonic() - ev[1] < 40:
        lines, font = fit_text(d, ev[0], 200, 2)
        for i, line in enumerate(lines):
            d.text((120, 196 + i * 20), line, font=font, fill=YELLOW, anchor="mt")
    else:
        done = p["done"]
        filled = done % 4 if p["mode"] == "foco" else (((done - 1) % 4) + 1 if done else 0)
        if p["mode"] == "longa":
            filled = 4
        for i in range(4):
            cx = 40 + i * 30
            if i < filled:
                d.ellipse((cx - 8, 198, cx + 8, 214), fill=(255, 110, 90))
            elif i == filled and p["mode"] == "foco":
                d.ellipse((cx - 8, 198, cx + 8, 214), outline=color, width=3)
            else:
                d.ellipse((cx - 8, 198, cx + 8, 214), fill=TRACK)
        d.text((220, 197), f"{done} foco{'s' if done != 1 else ''}", font=F_MD,
               fill=TEXT, anchor="ra")
    return img


RENDERERS = {"pc": render_pc, "tocando": render_tocando, "gpu": render_gpu,
             "cotacoes": render_cotacoes, "relogio": render_relogio,
             "internet": render_internet, "uso": render_uso, "pomodoro": render_pomodoro,
             "fotos": render_fotos}


class Sampler:
    def __init__(self, want_media=False):
        self.want_media = want_media
        self.enabled = set()
        self.photo_i = 0
        self.photo_mode = "preencher"
        self.internet = InternetMonitor()
        self.usage = UsageTracker()
        self.cpu_hist = collections.deque(maxlen=30)
        self.gpu_hist = collections.deque(maxlen=30)
        self.quotes = None
        self.quotes_at = 0.0
        net = psutil.net_io_counters()
        self.last_net = (net.bytes_recv, net.bytes_sent, time.time())
        psutil.cpu_percent(None)  # primeira chamada descartavel

    def current_photo(self):
        photos = list_photos()
        if not photos:
            return None
        i = self.photo_i % len(photos)
        return {"path": photos[i], "mode": self.photo_mode, "i": i, "n": len(photos),
                "animated": is_animated(photos[i])}

    def sample(self):
        self.usage.update()
        cpu = psutil.cpu_percent(interval=None)
        self.cpu_hist.append(cpu)
        vm = psutil.virtual_memory()
        net = psutil.net_io_counters()
        now = time.time()
        dt = max(now - self.last_net[2], 0.001)
        down = (net.bytes_recv - self.last_net[0]) / dt
        up = (net.bytes_sent - self.last_net[1]) / dt
        self.last_net = (net.bytes_recv, net.bytes_sent, now)
        gpu = read_gpu() if "gpu" in self.enabled else None
        if gpu:
            self.gpu_hist.append(gpu["util"])
        if "cotacoes" in self.enabled and time.time() - self.quotes_at > 60:  # no maximo 1x por minuto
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
            "foto": self.current_photo() if "fotos" in self.enabled else None,
            "internet": self.internet.check() if "internet" in self.enabled else None,
            "uso": self.usage.snapshot(),
            "pomodoro": POMODORO.snapshot(),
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


class UploadRefused(Exception):
    pass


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
        self.show_bytes(buf.getvalue(), FILENAME, "image/jpeg")

    def free_space(self):
        try:
            return int(self.get("/space.json").json().get("free"))
        except Exception:
            return None

    def show_gif(self, data):
        # sem espaco para a copia nova: apaga o GIF antigo antes de enviar
        free = self.free_space()
        if free is not None and free < len(data) + 150_000:
            try:
                self.get(f"/delete?file=/image/{GIF_FILENAME}")
            except requests.exceptions.RequestException:
                pass
            time.sleep(0.3)
        self.show_bytes(data, GIF_FILENAME, "image/gif")

    def show_bytes(self, data, filename, mime):
        try:
            r = self.session.post(
                f"{self.base}/doUpload?dir=/image/",
                files={"file": (filename, io.BytesIO(data), mime)},
                timeout=60,
            )
            if "FAIL" in r.text[:20].upper():
                raise UploadRefused(f"o aparelho recusou {filename} ({len(data) // 1024} KB)")
        except requests.exceptions.RequestException as e:
            # O firmware as vezes responde com cabecalhos duplicados, mas o
            # upload funciona; so relata erros de conexao de verdade.
            if "Content-Length" not in str(e) and "Data after" not in str(e):
                raise
        time.sleep(0.3)
        self.get(f"/set?img=/image//{filename}")


def _wait(stop, seconds):
    """Espera ate o fim do tempo, ate parar, ou ate alguem acordar o laco (WAKE)."""
    end = time.time() + seconds
    while not stop.is_set():
        if WAKE.is_set():
            WAKE.clear()
            return True
        left = end - time.time()
        if left <= 0:
            return False
        stop.wait(min(left, 0.5))
    return False


def run_loop(ip, get_cfg, stop, log=print, on_frame=None):
    """Laco principal. get_cfg() devolve {'screens': [...], 'interval': s, 'brightness': 0-100};
    e relido a cada volta, entao telas, intervalo e brilho podem mudar com o programa rodando.

    Regras de prioridade:
      - se a internet cair e a tela 'internet' estiver ativa, ela fica na tela como alerta;
      - com o Pomodoro rodando, ele aparece entre uma tela e outra (para o tempo andar)."""
    sampler = Sampler()
    tv = SmallTV(ip)
    configured = False
    last_brt = None
    i = skipped = 0
    pomo_turn = False
    while not stop.is_set():
        cfg = get_cfg()
        screens = list(cfg["screens"])
        interval = max(float(cfg["interval"]), MIN_INTERVAL)
        if not screens:
            log("Nenhuma tela ativa: adicione pelo menos uma.")
            _wait(stop, interval)
            continue
        woke = False
        try:
            if not configured:
                tv.setup(cfg["brightness"])
                configured, last_brt = True, cfg["brightness"]
                log(f"Conectado a {ip}")
            elif cfg["brightness"] != last_brt:
                tv.set_brightness(cfg["brightness"])
                last_brt = cfg["brightness"]
            sampler.want_media = "tocando" in screens
            sampler.enabled = set(screens)
            sampler.photo_mode = cfg.get("foto_modo", "preencher")
            state = sampler.sample()

            net = state["internet"]
            pomo_on = "pomodoro" in screens and state["pomodoro"]["running"]
            if net and not net["online"]:
                name = "internet"  # alerta: fica ate a conexao voltar
                log("Sem internet!")
            elif pomo_on and pomo_turn:
                name = "pomodoro"
            else:
                # com o Pomodoro rodando ele ja entra entre as telas: tira da rotacao normal
                rotation = [x for x in screens if x != "pomodoro"] if pomo_on else screens
                rotation = rotation or screens
                name = rotation[i % len(rotation)]
                i += 1
            # telas sem dados (sem GPU NVIDIA, nada tocando, sem internet) sao puladas
            needs = {"gpu": "gpu", "cotacoes": "quotes", "tocando": "media", "fotos": "foto"}.get(name)
            if needs and not state[needs]:
                skipped += 1
                if skipped < len(screens):
                    continue
                skipped = 0  # deu a volta sem nada novo: espera antes de tentar de novo
                log("Nenhuma tela com dados no momento.")
            else:
                skipped = 0
                pomo_turn = name != "pomodoro"
                img = RENDERERS[name](state)
                gif = None
                if name == "fotos" and state["foto"].get("animated"):
                    try:
                        gif = load_photo_gif(state["foto"]["path"], state["foto"]["mode"])
                    except Exception as e:
                        log(f"GIF não pôde ser convertido ({e}); mostrando o 1º quadro.")
                if gif:
                    try:
                        tv.show_gif(gif)
                    except UploadRefused as e:  # sem espaco/memoria: mostra o 1o quadro
                        log(f"GIF não coube no aparelho ({e}); mostrando o 1º quadro.")
                        tv.show(img)
                else:
                    tv.show(img)
                if name == "fotos":
                    sampler.photo_i += 1  # a proxima vez mostra a proxima foto
                if on_frame:
                    on_frame(name, img)
        except requests.exceptions.RequestException as e:
            configured = False  # refaz a configuracao quando o aparelho voltar
            log(f"Sem conexao com o aparelho ({type(e).__name__}). Tentando de novo...")
        except Exception as e:  # nao deixa o laco morrer por um erro isolado
            log(f"Erro: {e}")
        if _wait(stop, interval):  # botao do Pomodoro: mostra o relogio na hora
            pomo_turn = True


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
    sampler.enabled = set(screens)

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
        now = time.time()
        hist = collections.deque([22, 25, 24, 31, 28, 90, 26, 23, None, 27, 25, 24, 22, 23,
                                  26, 24, 25, 29, 24, 23], maxlen=30)
        demo_net = {"online": True, "google": 24.0, "router": 2.0, "gateway": "192.168.3.1",
                    "hist": hist, "down_since": None, "last_outage": (now - 3600, now - 3540)}
        if "internet" in screens:  # versao "caiu", para conferir o alerta
            off = dict(demo_net, online=False, google=None, down_since=now - 125, last_outage=None)
            RENDERERS["internet"]({**state, "internet": off}).save("preview_internet_caiu.png")
        if not state["internet"] or not state["internet"]["online"]:  # sem rede aqui: exemplo
            state["internet"] = demo_net
        state["uso"] = {"uptime": 2 * 86400 + 5 * 3600 + 12 * 60, "today_on": 6 * 3600 + 20 * 60,
                        "today_active": 4 * 3600 + 5 * 60,
                        "week": [(time.localtime(time.time() - b * 86400).tm_wday, v * 3600)
                                 for b, v in zip(range(6, -1, -1), (6.5, 7.2, 3.0, 8.4, 5.1, 2.2, 4.1))]}
        POMODORO.start()
        with POMODORO.lock:
            POMODORO.end_at = time.monotonic() + 14 * 60 + 23
            POMODORO.done = 1
        state["pomodoro"] = POMODORO.snapshot()
        if "fotos" in screens:  # foto de exemplo (gradiente) so para a previa
            import tempfile
            demo = Image.new("RGB", (640, 400))
            dd = ImageDraw.Draw(demo)
            for x in range(640):
                dd.line((x, 0, x, 400), fill=(30 + x // 4, 90, 200 - x // 5))
            dd.ellipse((220, 100, 420, 300), fill=(255, 200, 60))
            tmp = os.path.join(tempfile.gettempdir(), "demo_foto.png")
            demo.save(tmp)
            state["foto"] = {"path": tmp, "mode": "preencher", "i": 0, "n": 1}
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
