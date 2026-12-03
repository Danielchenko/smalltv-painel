"""
Painel SmallTV - janela para controlar o GeekMagic SmallTV (Ultra, 240x240).

Escolha o IP, adicione/remova/reordene as telas e clique em Iniciar.
Telas, intervalo e brilho podem ser mudados com o painel rodando.

Precisa do smalltv_monitor.py na mesma pasta.
"""
import ctypes
import json
import os
import queue
import re
import socket
import sys
import threading
import time
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    from PIL import ImageTk
    import smalltv_monitor as sm
except Exception:  # dependencias faltando: mostra um aviso legivel (pythonw nao tem console)
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(
        "Painel SmallTV",
        "Faltam bibliotecas ou o smalltv_monitor.py nao esta na mesma pasta.\n\n"
        "Abra o 'Abrir_Painel.bat' para instalar tudo automaticamente.\n\n"
        + traceback.format_exc(limit=1))
    sys.exit(1)

if not hasattr(sm, "run_loop"):  # smalltv_monitor.py de uma versao anterior
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror(
        "Painel SmallTV",
        "O arquivo smalltv_monitor.py desta pasta está desatualizado.\n\n"
        "Substitua-o pela versão mais nova (a que acompanha este painel) e abra de novo.")
    sys.exit(1)

try:  # icone na bandeja do sistema (perto do relogio); opcional
    import pystray
    from PIL import Image as PILImage, ImageDraw as PILDraw
except Exception:
    pystray = None

# chave -> nome mostrado na lista
LABELS = {
    "pc": "🖥  PC (CPU, RAM, disco, rede)",
    "tocando": "🎵  Tocando agora",
    "gpu": "🎮  GPU NVIDIA",
    "cotacoes": "💱  Cotações",
    "relogio": "🕒  Relógio e data",
    "fotos": "🖼  Fotos",
    "internet": "📶  Internet e ping",
    "uso": "⏱  Tempo de uso",
    "pomodoro": "🍅  Pomodoro",
}

# paleta (combina com as telas do aparelho)
BG, CARD, FIELD = "#0f1117", "#181c27", "#0c0e14"
FG, MUTED, LINE = "#e8ebf4", "#8a93ad", "#2a3042"
ACCENT, GREEN, YELLOW, RED = "#4f9dff", "#50dc82", "#ffc83c", "#ff5a5a"
AMBER = "#e9a21f"  # cor do SmallTV da foto
DEFAULT_CFG = {
    "ip": "192.168.3.43",
    "interval": 15,
    "brightness": 60,
    "screens": ["pc", "tocando", "gpu", "cotacoes", "relogio"],
    "pomodoro_focus": 25,
    "pomodoro_short": 5,
    "pomodoro_long": 15,
    "foto_modo": "preencher",  # 'preencher' (corta) ou 'ajustar' (barras pretas)
    "close_minimizes": True,   # X minimiza (so enquanto esta enviando)
    "auto_start": False,       # ja inicia o envio ao abrir
    "win_startup": False,      # abre com o Windows, minimizado
}
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "SmallTV")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
IP_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}(:\d+)?$")


def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        cfg.update({k: saved[k] for k in DEFAULT_CFG if k in saved})
        cfg["screens"] = [s for s in cfg["screens"] if s in LABELS]
    except Exception:
        pass
    return cfg


def save_cfg(cfg):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def rounded_rect(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
           x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


def apply_style(root):
    root.configure(bg=BG)
    st = ttk.Style()
    st.theme_use("clam")
    font = ("Segoe UI", 10)
    st.configure(".", background=BG, foreground=FG, font=font, borderwidth=0,
                 focuscolor=BG, troughcolor=FIELD)
    st.configure("TFrame", background=BG)
    st.configure("Card.TFrame", background=CARD)
    st.configure("TLabel", background=BG, foreground=FG)
    st.configure("Card.TLabel", background=CARD, foreground=FG)
    st.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
    st.configure("Section.TLabel", background=CARD, foreground=FG, font=("Segoe UI", 10, "bold"))
    st.configure("Title.TLabel", font=("Segoe UI", 17, "bold"))
    st.configure("Sub.TLabel", foreground=MUTED)
    st.configure("Status.TLabel", foreground=FG)
    st.configure("TEntry", fieldbackground=FIELD, foreground=FG, insertcolor=FG,
                 bordercolor=LINE, lightcolor=LINE, darkcolor=LINE, padding=6)
    st.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)],
           darkcolor=[("focus", ACCENT)], fieldbackground=[("disabled", CARD)],
           foreground=[("disabled", MUTED)])
    st.configure("TSpinbox", fieldbackground=FIELD, foreground=FG, insertcolor=FG,
                 bordercolor=LINE, lightcolor=LINE, darkcolor=LINE, arrowcolor=FG,
                 background=CARD, padding=4)
    st.configure("Horizontal.TScale", background=CARD, troughcolor=FIELD,
                 bordercolor=LINE, lightcolor=ACCENT, darkcolor=ACCENT)
    st.configure("TButton", background="#262c3d", foreground=FG, padding=(10, 6),
                 bordercolor="#262c3d", lightcolor="#262c3d", darkcolor="#262c3d")
    st.map("TButton", background=[("active", "#303852"), ("pressed", "#303852")])
    st.configure("TMenubutton", background="#262c3d", foreground=FG, padding=(12, 6),
                 arrowcolor=FG, bordercolor="#262c3d", lightcolor="#262c3d", darkcolor="#262c3d")
    st.map("TMenubutton", background=[("active", "#303852"), ("pressed", "#303852")])
    st.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
    st.configure("TNotebook.Tab", background="#202637", foreground=MUTED, padding=(14, 7),
                 borderwidth=0, font=("Segoe UI", 10))
    st.map("TNotebook.Tab", background=[("selected", CARD)], foreground=[("selected", FG)])
    st.configure("TRadiobutton", background=CARD, foreground=FG, focuscolor=CARD,
                 indicatorcolor=FIELD, font=("Segoe UI", 9))
    st.map("TRadiobutton", background=[("active", CARD)], indicatorcolor=[("selected", ACCENT)])
    st.configure("Accent.TButton", background=ACCENT, foreground="#08111f",
                 font=("Segoe UI", 11, "bold"), padding=(18, 9),
                 bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT)
    st.map("Accent.TButton", background=[("active", "#78b4ff"), ("pressed", "#78b4ff")])
    st.configure("Stop.TButton", background=RED, foreground="#240808",
                 font=("Segoe UI", 11, "bold"), padding=(18, 9),
                 bordercolor=RED, lightcolor=RED, darkcolor=RED)
    st.map("Stop.TButton", background=[("active", "#ff7c7c"), ("pressed", "#ff7c7c")])


def dark_titlebar(root):
    """Barra de titulo escura no Windows 10/11 (ignorado em outros sistemas)."""
    try:
        root.update()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10 antigo)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(ctypes.c_int(1)), ctypes.sizeof(ctypes.c_int))
    except Exception:
        pass


def tray_image(running):
    """Icone da bandeja: o do programa, com uma bolinha verde quando esta enviando."""
    base = PILImage.open(os.path.join(HERE, "painel.png")).convert("RGBA").resize((64, 64))
    if running:
        d = PILDraw.Draw(base)
        d.ellipse((38, 38, 62, 62), fill=(8, 10, 16, 255))
        d.ellipse((42, 42, 58, 58), fill=(80, 220, 130, 255))
    return base


STARTUP_FILE = os.path.join(
    os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "Startup",
    "PainelSmallTV.vbs")


def _pythonw():
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        exe = exe[:-len("python.exe")] + "pythonw.exe"
    return exe


def set_windows_startup(enable):
    """Liga/desliga a abertura junto com o Windows (um .vbs na pasta Inicializar)."""
    if enable:
        script = os.path.join(HERE, "SmallTV_Painel.pyw")
        vbs = ('Set sh = CreateObject("WScript.Shell")\r\n'
               f'sh.CurrentDirectory = "{HERE}"\r\n'
               f'sh.Run """{_pythonw()}"" ""{script}"" --minimizado", 1, False\r\n')
        os.makedirs(os.path.dirname(STARTUP_FILE), exist_ok=True)
        with open(STARTUP_FILE, "w", encoding="utf-8") as f:
            f.write(vbs)
    elif os.path.exists(STARTUP_FILE):
        os.remove(STARTUP_FILE)


def single_instance():
    """Impede abrir duas copias (as duas mandariam imagens ao mesmo tempo)."""
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 47815))
    except OSError:
        return None
    return sock


class App:
    def __init__(self, root):
        self.root = root
        self.cfg = load_cfg()  # dicionario simples: a thread de envio so le daqui
        self.events = queue.Queue()
        self.stop = None
        self.thread = None
        self.photo = None

        root.title("Painel SmallTV")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        apply_style(root)

        main = ttk.Frame(root, padding=(18, 14, 18, 16))
        main.grid()

        # ---------- cabecalho ----------
        head = ttk.Frame(main)
        head.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))
        ttk.Label(head, text="Painel SmallTV", style="Title.TLabel").pack(anchor="w")
        ttk.Label(head, text="Escolha o que aparece na telinha do seu GeekMagic",
                  style="Sub.TLabel").pack(anchor="w")

        # ---------- coluna esquerda: aparelho com a previa ----------
        left = ttk.Frame(main)
        left.grid(row=1, column=0, sticky="n", padx=(0, 18))
        self.canvas = tk.Canvas(left, width=290, height=290, bg=BG, highlightthickness=0)
        self.canvas.pack()
        rounded_rect(self.canvas, 4, 4, 286, 286, 30, fill=AMBER)
        rounded_rect(self.canvas, 17, 17, 273, 273, 14, fill="#050608")
        self.canvas.create_text(145, 145, text="Parado", fill="#5d667f",
                                font=("Segoe UI", 13), tags="hint")
        self.frame_label = ttk.Label(left, text="Prévia do que está no aparelho",
                                     style="Sub.TLabel", wraplength=280)
        self.frame_label.pack(pady=(8, 0))

        # ---------- coluna direita ----------
        right = ttk.Frame(main)
        right.grid(row=1, column=1, sticky="n")

        # Ajustes (conexao + tempo + brilho)
        c2 = ttk.Frame(right, style="Card.TFrame", padding=14)
        c2.pack(fill="x")
        ttk.Label(c2, text="Ajustes", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(c2, text="IP do SmallTV", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", pady=(10, 0))
        self.ip_var = tk.StringVar(value=self.cfg["ip"])
        self.ip_entry = ttk.Entry(c2, textvariable=self.ip_var, width=20)
        self.ip_entry.grid(row=1, column=1, columnspan=3, padx=(12, 0), pady=(10, 0), sticky="w")
        ttk.Label(c2, text="Tempo por tela", style="Card.TLabel").grid(
            row=2, column=0, sticky="w", pady=(10, 0))
        self.interval_var = tk.IntVar(value=int(self.cfg["interval"]))
        ttk.Spinbox(c2, from_=8, to=300, width=5, textvariable=self.interval_var,
                    command=self.on_adjust).grid(row=2, column=1, padx=(12, 6),
                                                 pady=(10, 0), sticky="w")
        ttk.Label(c2, text="segundos (mín. 8) — vale na hora", style="Muted.TLabel").grid(
            row=2, column=2, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Label(c2, text="Brilho", style="Card.TLabel").grid(
            row=3, column=0, sticky="w", pady=(12, 0))
        self.brt_var = tk.IntVar(value=int(self.cfg["brightness"]))
        ttk.Scale(c2, from_=0, to=100, variable=self.brt_var, length=190,
                  command=lambda _=None: self.on_adjust()).grid(
            row=3, column=1, columnspan=2, padx=(12, 0), pady=(12, 0), sticky="w")
        self.brt_label = ttk.Label(c2, text="", style="Card.TLabel", width=5, anchor="e")
        self.brt_label.grid(row=3, column=3, pady=(12, 0), sticky="e")
        self.interval_var.trace_add("write", lambda *_: self.on_adjust())

        # Telas
        c3 = ttk.Frame(right, style="Card.TFrame", padding=14)
        c3.pack(fill="x", pady=10)
        ttk.Label(c3, text="Telas", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(c3, text="Disponíveis", style="Muted.TLabel").grid(row=1, column=0,
                                                                    sticky="w", pady=(8, 3))
        ttk.Label(c3, text="Ativas — na ordem em que aparecem", style="Muted.TLabel").grid(
            row=1, column=2, sticky="w", pady=(8, 3))
        lb_opts = dict(height=6, width=27, exportselection=False, activestyle="none",
                       bg=FIELD, fg=FG, selectbackground=ACCENT, selectforeground="#08111f",
                       relief="flat", highlightthickness=1, highlightbackground=LINE,
                       highlightcolor=ACCENT, borderwidth=0, font=("Segoe UI", 10))
        self.avail_lb = tk.Listbox(c3, **lb_opts)
        self.active_lb = tk.Listbox(c3, **lb_opts)
        self.avail_lb.grid(row=2, column=0)
        self.active_lb.grid(row=2, column=2)
        btns = ttk.Frame(c3, style="Card.TFrame")
        btns.grid(row=2, column=1, padx=10)
        for text, cmd in (("Adicionar  ›", self.add), ("‹  Remover", self.remove),
                          ("▲  Subir", lambda: self.move(-1)), ("▼  Descer", lambda: self.move(1))):
            ttk.Button(btns, text=text, command=cmd, width=11).pack(pady=3)
        self.avail_lb.bind("<Double-Button-1>", lambda _e: self.add())
        self.active_lb.bind("<Double-Button-1>", lambda _e: self.remove())

        # Abas: Pomodoro | Fotos
        self.nb = ttk.Notebook(right)
        self.nb.pack(fill="x")
        c4 = ttk.Frame(self.nb, style="Card.TFrame", padding=14)
        self.nb.add(c4, text="  🍅  Pomodoro  ")
        self.pomo_label = ttk.Label(c4, text="", style="Card.TLabel")
        self.pomo_label.grid(row=0, column=0, columnspan=5, sticky="w")
        self.pomo_vars = {}
        row = ttk.Frame(c4, style="Card.TFrame")
        row.grid(row=1, column=0, columnspan=5, sticky="w", pady=(10, 8))
        for key, text in (("pomodoro_focus", "Foco"), ("pomodoro_short", "Pausa"),
                          ("pomodoro_long", "Pausa longa")):
            ttk.Label(row, text=text, style="Card.TLabel").pack(side="left")
            var = tk.IntVar(value=int(self.cfg[key]))
            self.pomo_vars[key] = var
            ttk.Spinbox(row, from_=1, to=120, width=4, textvariable=var,
                        command=self.on_pomo_change).pack(side="left", padx=(6, 4))
            ttk.Label(row, text="min", style="Muted.TLabel").pack(side="left", padx=(0, 14))
            var.trace_add("write", lambda *_: self.on_pomo_change())
        pb = ttk.Frame(c4, style="Card.TFrame")
        pb.grid(row=2, column=0, columnspan=5, sticky="w")
        self.pomo_btn = ttk.Button(pb, text="▶  Iniciar foco", command=sm.POMODORO.toggle, width=16)
        self.pomo_btn.pack(side="left")
        ttk.Button(pb, text="⏭  Pular fase", command=sm.POMODORO.skip, width=13).pack(
            side="left", padx=8)
        ttk.Button(pb, text="↺  Zerar", command=sm.POMODORO.reset, width=9).pack(side="left")
        ttk.Label(c4, text="Para aparecer no aparelho, adicione a tela Pomodoro em 'Ativas'. "
                           "Rodando, ela alterna com as outras telas.",
                  style="Muted.TLabel", wraplength=430).grid(row=3, column=0, columnspan=5,
                                                              sticky="w", pady=(8, 0))
        self.on_pomo_change()

        # ---- aba Fotos ----
        c5 = ttk.Frame(self.nb, style="Card.TFrame", padding=14)
        self.nb.add(c5, text="  🖼  Fotos  ")
        ttk.Label(c5, text="Suas imagens e GIFs: o painel converte para 240×240 sozinho (GIF continua animado).",
                  style="Muted.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        self.photo_lb = tk.Listbox(c5, height=6, width=30, exportselection=False,
                                   activestyle="none", bg=FIELD, fg=FG, selectbackground=ACCENT,
                                   selectforeground="#08111f", relief="flat", highlightthickness=1,
                                   highlightbackground=LINE, highlightcolor=ACCENT, borderwidth=0,
                                   font=("Segoe UI", 10))
        self.photo_lb.grid(row=1, column=0, sticky="nw", pady=(8, 0))
        self.photo_lb.bind("<<ListboxSelect>>", lambda _e: self.show_photo_preview())
        side = ttk.Frame(c5, style="Card.TFrame")
        side.grid(row=1, column=1, sticky="n", padx=(14, 0), pady=(8, 0))
        self.photo_prev = tk.Canvas(side, width=96, height=96, bg=FIELD, highlightthickness=1,
                                    highlightbackground=LINE)
        self.photo_prev.pack()
        ttk.Button(side, text="＋  Adicionar imagens…", command=self.add_photos,
                   width=20).pack(pady=(8, 3))
        brow = ttk.Frame(side, style="Card.TFrame")
        brow.pack()
        ttk.Button(brow, text="Remover", command=self.remove_photo, width=9).pack(side="left")
        ttk.Button(brow, text="Pasta", command=self.open_photos_folder, width=9).pack(
            side="left", padx=(4, 0))
        self.photo_mode = tk.StringVar(value=self.cfg.get("foto_modo", "preencher"))
        mrow = ttk.Frame(c5, style="Card.TFrame")
        mrow.grid(row=2, column=0, columnspan=2, sticky="w", pady=(10, 0))
        for value, text in (("preencher", "Preencher a tela (corta as bordas)"),
                            ("ajustar", "Mostrar inteira (barras pretas)")):
            ttk.Radiobutton(mrow, text=text, value=value, variable=self.photo_mode,
                            command=self.on_photo_mode).pack(side="left", padx=(0, 14))
        self.photo_hint = ttk.Label(c5, text="", style="Muted.TLabel", wraplength=430)
        self.photo_hint.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self.photo_paths = []
        self.photo_thumb = None
        self.refresh_photos()

        # ---------- rodape ----------
        bottom = ttk.Frame(main)
        bottom.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(16, 0))
        self.start_btn = ttk.Button(bottom, text="▶  Iniciar", style="Accent.TButton",
                                    command=self.toggle)
        self.start_btn.pack(side="left")
        self.dot = tk.Canvas(bottom, width=14, height=14, bg=BG, highlightthickness=0)
        self.dot.pack(side="left", padx=(16, 6))
        self.dot_item = self.dot.create_oval(2, 2, 12, 12, fill=MUTED, outline="")
        self.status = tk.StringVar()
        ttk.Label(bottom, textvariable=self.status, style="Status.TLabel",
                  wraplength=430).pack(side="left")
        self.set_status("idle", "Parado")

        # menu de opcoes (canto direito do rodape)
        self.opt_vars = {}
        mb = ttk.Menubutton(bottom, text="⚙  Opções")
        menu = tk.Menu(mb, tearoff=0, bg=CARD, fg=FG, activebackground=ACCENT,
                       activeforeground="#08111f", bd=0, font=("Segoe UI", 10))
        mb["menu"] = menu
        for key, text in (
                ("close_minimizes", "Fechar (X) manda para a bandeja, perto do relógio"
                 if pystray else "Fechar (X) minimiza enquanto estiver enviando"),
                ("auto_start", "Já iniciar o envio ao abrir o painel"),
                ("win_startup", "Abrir com o Windows (minimizado)")):
            var = tk.BooleanVar(value=bool(self.cfg[key]))
            self.opt_vars[key] = var
            menu.add_checkbutton(label=text, variable=var,
                                 command=lambda k=key: self.on_option(k))
        menu.add_separator()
        menu.add_command(label="Esconder janela", command=lambda: self.hide_window())
        menu.add_command(label="Sair do painel", command=self.quit_app)
        mb.pack(side="right")

        self.refresh_lists()
        self.on_adjust()
        self.root.after(150, self.poll)
        dark_titlebar(root)
        self.closing = False
        self.tray = None
        self.tray_state = None
        self.tray_notified = False
        self.setup_tray()
        if "--minimizado" in sys.argv:
            self.hide_window()
        if "--minimizado" in sys.argv or self.cfg["auto_start"]:
            self.root.after(800, self.start_sending)  # ja comeca a enviar

    # ---------------- status ----------------
    def set_status(self, kind, text):
        color = {"idle": MUTED, "busy": YELLOW, "ok": GREEN, "warn": YELLOW, "error": RED}[kind]
        self.dot.itemconfig(self.dot_item, fill=color)
        self.status.set(text)

    # ---------------- configuracao ----------------
    def on_adjust(self):
        if not hasattr(self, "brt_label"):
            return  # interface ainda sendo montada
        try:
            interval = int(self.interval_var.get())
        except (tk.TclError, ValueError):
            return
        self.cfg["interval"] = max(8, min(300, interval))
        self.cfg["brightness"] = int(float(self.brt_var.get()))
        self.brt_label.config(text=f"{self.cfg['brightness']}%")
        save_cfg(self.cfg)

    def on_pomo_change(self):
        try:
            vals = {k: max(1, min(120, int(v.get()))) for k, v in self.pomo_vars.items()}
        except (tk.TclError, ValueError):
            return
        self.cfg.update(vals)
        sm.POMODORO.configure(vals["pomodoro_focus"], vals["pomodoro_short"],
                              vals["pomodoro_long"])
        save_cfg(self.cfg)

    def update_pomodoro_label(self):
        p = sm.POMODORO.snapshot()
        names = {"foco": "Foco", "pausa": "Pausa", "longa": "Pausa longa"}
        mm, ss = divmod(int(p["remaining"]), 60)
        state = "rodando" if p["running"] else "pausado"
        self.pomo_label.config(text=f"{names[p['mode']]} · {mm:02d}:{ss:02d} · {state}"
                                    f" · {p['done']} foco{'s' if p['done'] != 1 else ''}")
        started = p["running"] or p["done"] or p["remaining"] < p["total"] - 1
        self.pomo_btn.config(text="⏸  Pausar" if p["running"] else (
            "▶  Continuar" if started else "▶  Iniciar foco"))

    def refresh_lists(self, select_active=None):
        self.avail_lb.delete(0, "end")
        self.active_lb.delete(0, "end")
        for key in LABELS:
            if key not in self.cfg["screens"]:
                self.avail_lb.insert("end", LABELS[key])
        for key in self.cfg["screens"]:
            self.active_lb.insert("end", LABELS[key])
        if select_active is not None and self.cfg["screens"]:
            self.active_lb.selection_set(max(0, min(select_active, len(self.cfg["screens"]) - 1)))
        save_cfg(self.cfg)

    def _available_keys(self):
        return [k for k in LABELS if k not in self.cfg["screens"]]

    def add(self):
        sel = self.avail_lb.curselection()
        if not sel:
            return
        key = self._available_keys()[sel[0]]
        self.cfg["screens"].append(key)
        self.refresh_lists(select_active=len(self.cfg["screens"]) - 1)

    def remove(self):
        sel = self.active_lb.curselection()
        if not sel:
            return
        del self.cfg["screens"][sel[0]]
        self.refresh_lists(select_active=sel[0])

    def move(self, delta):
        sel = self.active_lb.curselection()
        if not sel:
            return
        i, j = sel[0], sel[0] + delta
        screens = self.cfg["screens"]
        if 0 <= j < len(screens):
            screens[i], screens[j] = screens[j], screens[i]
            self.refresh_lists(select_active=j)

    # ---------------- envio ----------------
    def toggle(self):
        if self.thread and self.thread.is_alive():
            self.stop_sending()
        else:
            self.start_sending()

    def start_sending(self):
        ip = self.ip_var.get().strip()
        if not IP_RE.match(ip):
            messagebox.showwarning("IP inválido", "Digite o IP do SmallTV, por exemplo 192.168.3.43")
            return
        if not self.cfg["screens"]:
            messagebox.showwarning("Sem telas", "Adicione pelo menos uma tela em 'Ativas'.")
            return
        self.cfg["ip"] = ip
        save_cfg(self.cfg)
        self.ip_entry.state(["disabled"])
        self.start_btn.config(text="■  Parar", style="Stop.TButton")
        self.set_status("busy", f"Conectando a {ip}...")
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._worker, args=(ip, self.stop), daemon=True)
        self.thread.start()

    def _worker(self, ip, stop):
        try:
            sm.run_loop(ip, lambda: self.cfg, stop,
                        log=lambda m: self.events.put(("log", m)),
                        on_frame=lambda n, img: self.events.put(("frame", n, img.copy())))
        except Exception:
            self.events.put(("log", "Erro inesperado: " + traceback.format_exc(limit=2)))
        self.events.put(("stopped",))

    def stop_sending(self):
        if self.stop:
            self.stop.set()
        self.set_status("busy", "Parando...")

    def poll(self):
        try:
            while not self.closing:
                ev = self.events.get_nowait()
                if ev[0] == "log":
                    text = ev[1]
                    kind = "error" if text.startswith("Erro") else (
                        "warn" if text.startswith(("Sem conex", "Nenhuma")) else "ok")
                    self.set_status(kind, text)
                elif ev[0] == "frame":
                    name, img = ev[1], ev[2]
                    self.photo = ImageTk.PhotoImage(img)
                    self.canvas.delete("hint")
                    self.canvas.delete("screen")
                    self.canvas.create_image(25, 25, anchor="nw", image=self.photo, tags="screen")
                    self.frame_label.config(
                        text=f"{LABELS.get(name, name).split('  ', 1)[-1]} — enviado às "
                             f"{time.strftime('%H:%M:%S')}")
                    self.set_status("ok", "Rodando")
                elif ev[0] == "tray":
                    self.on_tray(ev[1])
                elif ev[0] == "stopped":
                    self.start_btn.config(text="▶  Iniciar", style="Accent.TButton")
                    self.ip_entry.state(["!disabled"])
                    if not self.status.get().startswith("Erro"):
                        self.set_status("idle", "Parado")
        except queue.Empty:
            pass
        if self.closing:  # fechou durante este ciclo: nao mexe mais nos widgets
            return
        self.ticks = getattr(self, "ticks", 0) + 1
        if self.ticks % 6 == 1:
            self.update_pomodoro_label()
            self.update_tray()
        self.root.after(150, self.poll)

    # ---------------- fotos ----------------
    def refresh_photos(self, select=None):
        self.photo_paths = sm.list_photos()
        self.photo_lb.delete(0, "end")
        for path in self.photo_paths:
            self.photo_lb.insert("end", os.path.basename(path))
        n = len(self.photo_paths)
        self.photo_hint.config(text=(
            f"{n} imagem(ns). Adicione a tela Fotos em 'Ativas': uma foto por vez, em ordem."
            if n else "Nenhuma imagem ainda. Clique em Adicionar imagens."))
        if select is not None and n:
            self.photo_lb.selection_set(max(0, min(select, n - 1)))
        self.show_photo_preview()

    def show_photo_preview(self):
        self.photo_prev.delete("all")
        sel = self.photo_lb.curselection()
        if not sel or sel[0] >= len(self.photo_paths):
            return
        try:
            img = sm.load_photo_image(self.photo_paths[sel[0]], self.photo_mode.get())
            self.photo_thumb = ImageTk.PhotoImage(img.resize((96, 96)))
            self.photo_prev.create_image(0, 0, anchor="nw", image=self.photo_thumb)
        except Exception:
            self.photo_prev.create_text(48, 48, text="erro", fill=MUTED)

    def add_photos(self):
        paths = filedialog.askopenfilenames(
            parent=self.root, title="Escolha as imagens",
            filetypes=[("Imagens", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"),
                       ("Todos os arquivos", "*.*")])
        if not paths:
            return
        added, skipped = sm.add_photos(paths)
        if added and "fotos" not in self.cfg["screens"]:
            self.cfg["screens"].append("fotos")  # ja deixa a tela ativa
            self.refresh_lists()
        self.refresh_photos(select=10**6)  # clamp -> ultima
        self.set_status("ok", f"{len(added)} imagem(ns) adicionada(s)")
        if skipped:
            messagebox.showwarning(
                "Painel SmallTV",
                "Estes arquivos não são imagens válidas e foram ignorados:\n\n"
                + "\n".join(os.path.basename(p) for p in skipped[:10]))

    def remove_photo(self):
        sel = self.photo_lb.curselection()
        if not sel:
            return
        sm.remove_photo(self.photo_paths[sel[0]])  # so apaga a copia do programa
        self.refresh_photos(select=sel[0])

    def open_photos_folder(self):
        folder = sm.photos_dir()
        try:
            os.startfile(folder)
        except (AttributeError, OSError):
            messagebox.showinfo("Painel SmallTV", f"As imagens ficam em:\n{folder}")

    def on_photo_mode(self):
        self.cfg["foto_modo"] = self.photo_mode.get()
        save_cfg(self.cfg)
        self.show_photo_preview()

    # ---------------- bandeja do sistema ----------------
    def setup_tray(self):
        if pystray is None:
            return
        try:
            put = self.events.put
            menu = pystray.Menu(
                pystray.MenuItem("Abrir painel", lambda *_: put(("tray", "show")), default=True),
                pystray.MenuItem(
                    lambda item: "Parar envio" if self.sending() else "Iniciar envio",
                    lambda *_: put(("tray", "toggle"))),
                pystray.MenuItem("Pomodoro: iniciar / pausar", lambda *_: put(("tray", "pomo"))),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Sair", lambda *_: put(("tray", "quit"))))
            self.tray = pystray.Icon("SmallTV", tray_image(False), "Painel SmallTV", menu)
            self.tray.run_detached()
        except Exception:
            self.tray = None  # sem bandeja: cai no comportamento de minimizar

    def sending(self):
        return bool(self.thread and self.thread.is_alive())

    def update_tray(self):
        if not self.tray:
            return
        running = self.sending()
        if running != self.tray_state:
            self.tray_state = running
            try:
                self.tray.icon = tray_image(running)
                self.tray.title = "Painel SmallTV — " + ("enviando" if running else "parado")
                self.tray.update_menu()
            except Exception:
                pass

    def hide_window(self):
        if self.tray:
            self.root.withdraw()
            if not self.tray_notified:
                self.tray_notified = True
                try:
                    self.tray.notify("O painel continua rodando aqui, perto do relógio. "
                                     "Clique no ícone para abrir.", "Painel SmallTV")
                except Exception:
                    pass
        else:
            self.root.iconify()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass

    def on_tray(self, action):
        if action == "show":
            self.show_window()
        elif action == "toggle":
            self.toggle()
        elif action == "pomo":
            sm.POMODORO.toggle()
        elif action == "quit":
            self.quit_app()

    def on_option(self, key):
        value = bool(self.opt_vars[key].get())
        if key == "win_startup":
            try:
                set_windows_startup(value)
            except OSError as e:
                self.opt_vars[key].set(not value)
                messagebox.showerror("Painel SmallTV", f"Não consegui alterar a inicialização:\n{e}")
                return
        self.cfg[key] = value
        save_cfg(self.cfg)

    def on_close(self):
        if self.cfg.get("close_minimizes", True) and (self.tray or self.sending()):
            self.hide_window()  # bandeja (ou barra de tarefas, sem pystray)
            return
        self.quit_app()

    def quit_app(self):
        self.closing = True
        if self.stop:
            self.stop.set()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()


def set_icon(root):
    """Icone na barra de titulo e na barra de tarefas (painel.ico no Windows, PNG nos outros)."""
    try:
        if os.name != "nt":
            raise OSError
        root.iconbitmap(os.path.join(HERE, "painel.ico"))
    except Exception:
        try:
            root._icon = tk.PhotoImage(file=os.path.join(HERE, "painel.png"))
            root.iconphoto(True, root._icon)
        except Exception:
            pass


def main():
    try:  # agrupa na barra de tarefas com o nosso icone (e nao com o do Python)
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SmallTV.Painel")
    except Exception:
        pass
    root = tk.Tk()
    lock = single_instance()
    if lock is None:
        root.withdraw()
        messagebox.showinfo("Painel SmallTV", "O painel já está aberto (procure na barra de tarefas).")
        return
    root._lock = lock  # mantem a porta ocupada enquanto o programa roda
    set_icon(root)
    try:
        App(root)
        root.mainloop()
    except Exception:
        with open(os.path.join(HERE, "erro.log"), "w", encoding="utf-8") as f:
            f.write(traceback.format_exc())
        messagebox.showerror("Painel SmallTV", "Ocorreu um erro. Detalhes em erro.log, na pasta do programa.")


if __name__ == "__main__":
    main()
