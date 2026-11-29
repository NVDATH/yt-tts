# ==============================================================================
# YouTube Live TTS Reader (wxPython Edition)
# ==============================================================================
# ติดตั้งไลบรารีสำหรับรันทดสอบเอง:
#   pip install wxPython pytchat "edge-tts>=7.3.1" gTTS pygame certifi pywin32
#
# สร้างไฟล์ .exe (โฟลเดอร์ sounds จะถูกฝังเข้าไปด้วย):
#   pyinstaller --noconsole --onefile --collect-all certifi ^
#       --hidden-import pygame._sdl2.audio --add-data "sounds;sounds" ^
#       --name yt_tts yt_tts.py
# ==============================================================================

import asyncio
import json
import os
import queue
import random
import re
import sys
import tempfile
import threading
import time
from collections import deque
from datetime import datetime

import certifi
import edge_tts
from gtts import gTTS
import pygame
import pytchat
from pytchat import exceptions as pytchat_exc
import wx

# SAPI5 ใช้ได้เฉพาะ Windows (ต้องมี pywin32) ถ้าไม่มีก็ตัดตัวเลือกนี้ออกอัตโนมัติ
try:
    import pythoncom
    import win32com.client

    SAPI_AVAILABLE = sys.platform == "win32"
except Exception:  # pragma: no cover
    SAPI_AVAILABLE = False

# บังคับใช้ SSL Certificate ของ certifi เพื่อป้องกันปัญหา HTTPS/WSS บน Windows Standalone
os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

# ------------------------------------------------------------------------------
# ค่าคงที่
# ------------------------------------------------------------------------------
# หมายเหตุ: ช่วงนี้ th-TH-PremwadeeNeural ไม่ส่งเสียงกลับ (NoAudioReceived) ขณะที่ Niwat ใช้ได้
DEFAULT_EDGE_VOICE = "th-TH-NiwatNeural"
EDGE_BAD_SECONDS = 600  # เสียงที่ล้มจะถูกพักไว้ก่อน 10 นาที
# Microsoft เปลี่ยนระบบยืนยันตัวตน (Sec-MS-GEC) เมื่อ 2026-10-12
# edge-tts ต่ำกว่า 7.3.1 จึงใช้งานไม่ได้
EDGE_TTS_MIN_VERSION = (7, 3, 1)
# Microsoft มักตอบกลับว่างเป็นครั้งคราว (NoAudioReceived) การลองใหม่มักหายได้
EDGE_RETRIES = 2

QUEUE_MAX = 6  # คิวข้อความที่รออ่าน เกินนี้จะทิ้งข้อความธรรมดาที่เก่าที่สุด
ALERT_GAP = 0.4  # เว้นช่วงหลังเสียงเตือน (วินาที)
HISTORY_MAX = 100
RECONNECT_DELAYS = [3, 6, 10, 15, 20, 30, 30, 30]  # วินาทีที่รอก่อนเชื่อมต่อแชทใหม่

ENGINE_LABELS = {
    "edge": "Edge TTS (ออนไลน์)",
    "gtts": "Google TTS / gTTS (ออนไลน์)",
    "sapi": "SAPI5 (เสียงในเครื่อง Windows)",
}
SELECTABLE_ENGINES = ["edge", "gtts"] + (["sapi"] if SAPI_AVAILABLE else [])
GTTS_VOICES = ["ภาษาไทย (th)"]  # gTTS ไม่มีให้เลือกเสียง มีแค่ภาษา

# หมวดข้อความ: (รหัสภายใน, ป้ายที่แสดง, ค่าเริ่มต้น)
CONTENT_TYPES = [
    ("normal", "ข้อความแชทปกติ (Normal Chat)", False),
    ("superchat", "Super Chat (โดเนทข้อความ)", True),
    ("sticker", "Super Sticker (โดเนทสติกเกอร์)", True),
    ("member", "New Member / Milestone (สมัครสมาชิกใหม่)", True),
]

# ตัวเลือกเสียง: (ป้ายที่แสดง, ค่าเริ่มต้น)
OPT_RANDOM, OPT_FALLBACK, OPT_ALERTS = 0, 1, 2
VOICE_OPTIONS = [
    ("สุ่มเสียงอัตโนมัติ (จากเสียงของ Engine ที่เลือก)", False),
    ("ใช้เสียงสำรองอัตโนมัติหากเสียงหลักขัดข้อง (Edge, gTTS, SAPI5)", True),
    ("เล่นเสียงเตือนก่อนอ่าน Super Chat / Sticker / สมาชิกใหม่", True),
]

# เสียงเตือน: วางไฟล์ในโฟลเดอร์ "sounds" ตั้งชื่อตามนี้ (นามสกุล wav/mp3/ogg/flac)
ALERT_KEYS = ["membership", "superchat", "supersticker"]
SOUND_EXTS = (".wav", ".mp3", ".ogg", ".flac")

# สีของการ์ดแสดงข้อความ: (พื้นหลัง, ตัวอักษร)
KIND_COLORS = {
    "normal": ("#202124", "#FFFFFF"),
    "superchat": ("#F9C500", "#000000"),
    "supersticker": ("#00BCD4", "#000000"),
    "membership": ("#1B8A3A", "#FFFFFF"),
    "test": ("#3A3A8F", "#FFFFFF"),
    "idle": ("#202124", "#BBBBBB"),
}

# ตัวกรองรายชื่อเสียง SAPI5 (เสียง "Online (Natural)" จะเก็บเฉพาะรุ่น Multilingual)
SAPI_FILTERS = [
    "เสียงในเครื่อง + Online Multilingual",
    "เฉพาะเสียงในเครื่อง (ออฟไลน์)",
    "เฉพาะ Online Multilingual",
    "ทั้งหมด",
]


# ------------------------------------------------------------------------------
# ฟังก์ชันช่วย
# ------------------------------------------------------------------------------
def sound_dirs():
    """โฟลเดอร์ที่จะหาไฟล์เสียงเตือน: ข้าง .exe ก่อน (แก้ไขได้โดยไม่ต้อง build ใหม่) แล้วค่อยที่ฝังไว้ใน exe"""
    dirs = []
    if getattr(sys, "frozen", False):
        dirs.append(os.path.join(os.path.dirname(sys.executable), "sounds"))
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            dirs.append(os.path.join(meipass, "sounds"))
    else:
        dirs.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds"))
    return dirs


def find_alert_sound(key):
    for d in sound_dirs():
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in sorted(names):
            stem, ext = os.path.splitext(name)
            if stem.lower() == key and ext.lower() in SOUND_EXTS:
                return os.path.join(d, name)
    return None


def is_sapi_online(name):
    return "online" in name.lower()


def filter_sapi_voices(names, mode):
    """mode คือ index ของ SAPI_FILTERS"""
    result = []
    for n in names:
        online = is_sapi_online(n)
        multi = "multilingual" in n.lower()
        if mode == 0:
            keep = (not online) or multi
        elif mode == 1:
            keep = not online
        elif mode == 2:
            keep = online and multi
        else:
            keep = True
        if keep:
            result.append(n)
    return result


def format_ago(seconds):
    if seconds < 60:
        return f"{seconds} วินาที"
    return f"{seconds // 60} นาที"


class DropQueue:
    """คิวที่มีขนาดจำกัด: เต็มแล้วทิ้งข้อความธรรมดาที่เก่าที่สุด ส่วน Super Chat/สมาชิกใหม่/ทดสอบ ได้อ่านก่อน"""

    def __init__(self, maxlen):
        self.maxlen = maxlen
        self.items = []
        self.cond = threading.Condition()

    @staticmethod
    def _is_priority(item):
        return bool(item.get("alert")) or item.get("is_test", False)

    def put(self, item):
        """คืนจำนวนข้อความที่ถูกทิ้ง"""
        dropped = 0
        with self.cond:
            self.items.append(item)
            while len(self.items) > self.maxlen:
                idx = next(
                    (i for i, it in enumerate(self.items[:-1]) if not self._is_priority(it)),
                    0,
                )
                del self.items[idx]
                dropped += 1
            self.cond.notify()
        return dropped

    def get(self, timeout=0.5):
        with self.cond:
            if not self.items:
                self.cond.wait(timeout)
            if not self.items:
                return None
            idx = next((i for i, it in enumerate(self.items) if self._is_priority(it)), 0)
            return self.items.pop(idx)

    def clear(self):
        with self.cond:
            n = len(self.items)
            self.items.clear()
            return n


def clean_text_for_tts(text):
    if not text:
        return ""
    # ลบอักขระควบคุม และอักขระที่ทำให้ XML/SSML ของ TTS เสียรูปแบบ
    cleaned = re.sub(r"[\x00-\x1F\x7F]", " ", str(text))
    cleaned = re.sub(r'[<>"&]', " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def make_item(kind, author, message, tag, speech, is_test=False):
    return {
        "kind": kind,  # normal / superchat / supersticker / membership / test
        "alert": kind if kind in ALERT_KEYS else None,
        "author": author,
        "message": message,
        "tag": tag,
        "speech": speech,
        "is_test": is_test,
        "time": datetime.now().strftime("%H:%M:%S"),
    }


# ------------------------------------------------------------------------------
# หน้าต่างแสดงข้อความตัวใหญ่ (ย่อไว้เบื้องหลังแล้วแว่บมาดูได้)
# ------------------------------------------------------------------------------
class DisplayFrame(wx.Frame):
    def __init__(self, owner, settings):
        super().__init__(None, title="ข้อความที่กำลังอ่าน", size=(900, 680))
        self.owner = owner
        self.closing_for_real = False
        self.reading = False
        self.last_done = None
        self.msg_size = int(settings.get("msg_size", 44))

        panel = wx.Panel(self)
        outer = wx.BoxSizer(wx.VERTICAL)

        self.status = wx.StaticText(panel, label="รอข้อความ...")
        outer.Add(self.status, 0, wx.EXPAND | wx.ALL, 8)

        # การ์ดสี: ป้ายประเภท / ชื่อผู้ส่ง / ข้อความ
        self.card = wx.Panel(panel)
        self.tag = wx.StaticText(self.card, label="")
        self.author = wx.StaticText(self.card, label="", style=wx.ST_ELLIPSIZE_END)
        self.message = wx.TextCtrl(
            self.card,
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.BORDER_NONE | wx.TE_RICH2,
            name="ข้อความที่กำลังอ่าน",
        )
        card_sizer = wx.BoxSizer(wx.VERTICAL)
        card_sizer.Add(self.tag, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 16)
        card_sizer.Add(self.author, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        card_sizer.Add(self.message, 1, wx.EXPAND | wx.ALL, 16)
        self.card.SetSizer(card_sizer)
        outer.Add(self.card, 3, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        hist_lbl = wx.StaticText(panel, label="ประวัติข้อความที่อ่านแล้ว (ล่าสุดอยู่บนสุด) (&H):")
        self.history = wx.ListBox(panel, name="ประวัติข้อความที่อ่านแล้ว")
        outer.Add(hist_lbl, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        outer.Add(self.history, 1, wx.EXPAND | wx.ALL, 8)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.smaller_btn = wx.Button(panel, label="ตัวอักษรเล็กลง")
        self.bigger_btn = wx.Button(panel, label="ตัวอักษรใหญ่ขึ้น")
        self.skip_btn = wx.Button(panel, label="ข้ามข้อความ")
        self.top_chk = wx.CheckBox(panel, label="อยู่บนสุดเสมอ (&T)")
        row.Add(self.smaller_btn, 0, wx.RIGHT, 6)
        row.Add(self.bigger_btn, 0, wx.RIGHT, 6)
        row.Add(self.skip_btn, 0, wx.RIGHT, 12)
        row.Add(self.top_chk, 0, wx.ALIGN_CENTER_VERTICAL)
        outer.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        panel.SetSizer(outer)

        self.smaller_btn.Bind(wx.EVT_BUTTON, lambda e: self.change_size(-6))
        self.bigger_btn.Bind(wx.EVT_BUTTON, lambda e: self.change_size(+6))
        self.skip_btn.Bind(wx.EVT_BUTTON, lambda e: self.owner.on_skip())
        self.top_chk.Bind(wx.EVT_CHECKBOX, self.on_topmost)
        self.Bind(wx.EVT_CLOSE, self.on_close)

        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda e: self.refresh_status(), self.timer)
        self.timer.Start(1000)

        self.SetMinSize((520, 420))
        self.apply_geometry(settings.get("geometry"))
        if settings.get("topmost"):
            self.top_chk.SetValue(True)
            self.ToggleWindowStyle(wx.STAY_ON_TOP)
        self.show_idle()

    # --- การจัดตำแหน่งและขนาด ---
    def apply_geometry(self, geom):
        try:
            x, y, w, h = [int(v) for v in geom]
            if wx.Display.GetFromPoint(wx.Point(x + 20, y + 20)) != wx.NOT_FOUND:
                self.SetSize(wx.Rect(x, y, max(w, 520), max(h, 420)))
        except Exception:
            pass

    def export_settings(self):
        pos, size = self.GetPosition(), self.GetSize()
        if self.IsIconized() or self.IsMaximized():
            geom = None
        else:
            geom = [pos.x, pos.y, size.width, size.height]
        return {
            "msg_size": self.msg_size,
            "topmost": self.top_chk.GetValue(),
            "geometry": geom,
        }

    def on_topmost(self, event):
        want = self.top_chk.GetValue()
        has = bool(self.GetWindowStyleFlag() & wx.STAY_ON_TOP)
        if want != has:
            self.ToggleWindowStyle(wx.STAY_ON_TOP)
        self.owner.save_settings()

    def change_size(self, delta):
        self.msg_size = max(18, min(140, self.msg_size + delta))
        self.apply_fonts()
        self.owner.save_settings()

    def apply_fonts(self):
        self.tag.SetFont(wx.Font(wx.FontInfo(max(12, self.msg_size // 2)).Bold()))
        self.author.SetFont(wx.Font(wx.FontInfo(int(self.msg_size * 1.15)).Bold()))
        self.message.SetFont(wx.Font(wx.FontInfo(self.msg_size)))
        self.status.SetFont(wx.Font(wx.FontInfo(14)))
        self.card.Layout()
        self.Layout()

    # --- แสดงผล ---
    def _paint(self, kind, tag, author, message):
        bg, fg = KIND_COLORS.get(kind, KIND_COLORS["normal"])
        bg_c, fg_c = wx.Colour(bg), wx.Colour(fg)
        for w in (self.card, self.tag, self.author, self.message):
            w.SetBackgroundColour(bg_c)
            w.SetForegroundColour(fg_c)
        self.tag.SetLabel(tag)
        self.author.SetLabel(author)
        self.apply_fonts()
        self.message.SetValue(message)
        attr = wx.TextAttr(fg_c, bg_c, wx.Font(wx.FontInfo(self.msg_size)))
        self.message.SetStyle(0, len(message), attr)
        self.message.SetDefaultStyle(attr)
        self.card.Refresh()

    def show_idle(self):
        self._paint("idle", "", "รอข้อความ...", "")

    def show_item(self, item):
        message = item["message"] or {
            "supersticker": "ส่งสติกเกอร์",
            "membership": "เข้าร่วมเป็นสมาชิกใหม่",
        }.get(item["kind"], "")
        self._paint(item["kind"], item["tag"], item["author"], message)
        self.reading = True
        if not item["is_test"]:
            line = f"{item['time']}  "
            if item["tag"]:
                line += f"[{item['tag']}] "
            line += f"{item['author']}: {item['message']}"
            self.history.Insert(line, 0)
            while self.history.GetCount() > HISTORY_MAX:
                self.history.Delete(self.history.GetCount() - 1)
        self.refresh_status()

    def set_finished(self):
        self.reading = False
        self.last_done = time.time()
        self.refresh_status()

    def refresh_status(self):
        parts = []
        if self.reading:
            parts.append("● กำลังอ่านอยู่")
        elif self.last_done:
            parts.append(f"อ่านเสร็จเมื่อ {format_ago(int(time.time() - self.last_done))} ที่แล้ว")
        else:
            parts.append("รอข้อความ...")
        if self.owner.dropped_total:
            parts.append(f"ข้ามไป {self.owner.dropped_total} ข้อความ (อ่านไม่ทัน)")
        self.status.SetLabel(" · ".join(parts))

    def on_close(self, event):
        if self.closing_for_real:
            self.timer.Stop()
            event.Skip()
        else:
            self.Hide()  # ปิดหน้าต่างนี้แล้วเปิดใหม่ได้จากปุ่มในหน้าต่างหลัก


# ------------------------------------------------------------------------------
# หน้าต่างหลัก
# ------------------------------------------------------------------------------
class YouTubeTTSFrame(wx.Frame):
    def __init__(self):
        super().__init__(
            None,
            title="YouTube Live TTS Reader",
            size=(580, 840),
        )
        self.SetMinSize((540, 660))

        # ตัวแปรควบคุมระบบ
        self.is_running = False
        self.speech_queue = DropQueue(QUEUE_MAX)  # รอสังเคราะห์เสียง
        self.play_queue = queue.Queue(maxsize=1)  # สังเคราะห์เสร็จแล้ว รอเล่น (เตรียมไว้ล่วงหน้า 1 ข้อความ)
        self.skip_event = threading.Event()
        self.dropped_total = 0
        self.edge_voices = ["th-TH-NiwatNeural", "th-TH-PremwadeeNeural"]
        self.edge_bad = {}  # ชื่อเสียง -> เวลาที่ล้มล่าสุด
        self.sapi_all = []  # รายชื่อดิบที่ SAPI5 รายงาน
        self.sapi_voices = []  # หลังผ่านตัวกรอง
        self.pref_voice = {}  # เสียงที่เลือกไว้ของแต่ละเอนจิน
        self.cfg = {}  # ค่าตั้งค่าที่ thread อื่นอ่านได้อย่างปลอดภัย (อัปเดตจาก GUI thread เท่านั้น)
        self._loading = True
        self._sapi_dev_warned = False
        self.edge_loop = None

        self.settings = self.load_settings()

        # เริ่มระบบเสียง Pygame (ถ้าเปิดไม่ได้ก็ยังใช้ SAPI5 ได้ จะลองเปิดใหม่ตอนเล่นเสียง)
        self.mixer_device = ""
        try:
            pygame.mixer.init()
        except Exception as e:
            print(f"เปิดระบบเสียง pygame ไม่สำเร็จ: {e}")
        self.output_devices = self.list_output_devices()

        self.init_ui()
        self.setup_accelerators()
        self.Centre()

        self.apply_settings(self.settings)
        self._loading = False
        self.populate_voices()
        self.refresh_cfg()
        self.check_edge_tts_version()
        self.log_alert_sounds()

        # หน้าต่างแสดงข้อความตัวใหญ่
        self.display = DisplayFrame(self, self.settings.get("display", {}))
        self.display.Show()
        self.url_text.SetFocus()

        threading.Thread(target=self.load_voices_thread, daemon=True).start()
        threading.Thread(target=self.synth_worker, daemon=True).start()
        threading.Thread(target=self.play_worker, daemon=True).start()

        self.Bind(wx.EVT_CLOSE, self.on_close)

    # ------------------------------------------------------------------
    # การตั้งค่า (บันทึกเป็น JSON ในโฟลเดอร์ข้อมูลผู้ใช้)
    # ------------------------------------------------------------------
    def settings_path(self):
        try:
            d = wx.StandardPaths.Get().GetUserDataDir()
            os.makedirs(d, exist_ok=True)
            return os.path.join(d, "settings.json")
        except Exception:
            return None

    def load_settings(self):
        path = self.settings_path()
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
            except Exception as e:
                print(f"อ่านไฟล์ตั้งค่าไม่สำเร็จ: {e}")
        return {}

    def save_settings(self):
        if self._loading:
            return
        path = self.settings_path()
        if not path:
            return
        try:
            data = {
                "url": self.url_text.GetValue(),
                "engine": self.current_engine(),
                "voices": self.pref_voice,
                "sapi_filter": self.sapi_filter_choice.GetSelection(),
                "options": [self.options_list.IsChecked(i) for i in range(len(VOICE_OPTIONS))],
                "types": {
                    key: self.types_list.IsChecked(i)
                    for i, (key, _, _) in enumerate(CONTENT_TYPES)
                },
                "speed": self.speed_slider.GetValue(),
                "volume": self.volume_slider.GetValue(),
                "device": (
                    self.device_choice.GetStringSelection()
                    if self.device_choice.GetSelection() > 0
                    else ""
                ),
            }
            if getattr(self, "display", None):
                data["display"] = self.display.export_settings()
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception as e:
            print(f"บันทึกไฟล์ตั้งค่าไม่สำเร็จ: {e}")

    def apply_settings(self, st):
        """นำค่าที่บันทึกไว้มาใส่ใน control (ข้ามค่าที่ไม่มีหรือผิดรูปแบบ)"""
        try:
            self.url_text.SetValue(str(st.get("url", "")))

            engine = st.get("engine")
            if engine in SELECTABLE_ENGINES:
                self.engine_choice.SetSelection(SELECTABLE_ENGINES.index(engine))
            self.sapi_filter_choice.Enable(self.current_engine() == "sapi")

            sf = st.get("sapi_filter")
            if isinstance(sf, int) and 0 <= sf < len(SAPI_FILTERS):
                self.sapi_filter_choice.SetSelection(sf)

            voices = st.get("voices")
            if isinstance(voices, dict):
                self.pref_voice.update({k: v for k, v in voices.items() if isinstance(v, str)})

            opts = st.get("options")
            if isinstance(opts, list):
                for i, v in enumerate(opts[: len(VOICE_OPTIONS)]):
                    self.options_list.Check(i, bool(v))

            types = st.get("types")
            if isinstance(types, dict):
                for i, (key, _, _) in enumerate(CONTENT_TYPES):
                    if key in types:
                        self.types_list.Check(i, bool(types[key]))

            speed = st.get("speed")
            if isinstance(speed, int):
                self.speed_slider.SetValue(max(50, min(200, speed)))
            volume = st.get("volume")
            if isinstance(volume, int):
                self.volume_slider.SetValue(max(0, min(100, volume)))

            dev = st.get("device")
            if dev and dev in self.output_devices:
                self.device_choice.SetStringSelection(dev)
        except Exception as e:
            print(f"นำค่าตั้งค่ามาใช้ไม่สำเร็จ: {e}")

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def init_ui(self):
        panel = wx.Panel(self)
        main_sizer = wx.BoxSizer(wx.VERTICAL)

        # --- ส่วนที่ 1: ช่องใส่ URL ---
        url_box = wx.StaticBox(panel, label="การเชื่อมต่อไลฟ์สด")
        url_sizer = wx.StaticBoxSizer(url_box, wx.VERTICAL)

        url_lbl = wx.StaticText(url_box, label="YouTube Live &URL หรือ Video ID:")
        self.url_text = wx.TextCtrl(url_box, name="YouTube Live URL หรือ Video ID")
        self.url_text.SetHint("วางลิงก์ไลฟ์สดหรือรหัส Video ID 11 หลักที่นี่")

        url_sizer.Add(url_lbl, 0, wx.ALL, 5)
        url_sizer.Add(self.url_text, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        main_sizer.Add(url_sizer, 0, wx.EXPAND | wx.ALL, 10)

        # --- ส่วนที่ 2: ตั้งค่าเสียง ---
        voice_box = wx.StaticBox(panel, label="ตั้งค่าเสียงอ่าน (TTS)")
        voice_sizer = wx.StaticBoxSizer(voice_box, wx.VERTICAL)

        grid = wx.FlexGridSizer(rows=0, cols=2, vgap=6, hgap=8)
        grid.AddGrowableCol(1)

        engine_lbl = wx.StaticText(voice_box, label="เอนจินเสียง (&E):")
        self.engine_choice = wx.Choice(
            voice_box,
            choices=[ENGINE_LABELS[e] for e in SELECTABLE_ENGINES],
            name="เอนจินเสียง",
        )
        self.engine_choice.SetSelection(0)
        self.engine_choice.Bind(wx.EVT_CHOICE, self.on_engine_changed)

        sapi_filter_lbl = wx.StaticText(voice_box, label="ตัวกรองเสียง SAPI5 (&F):")
        self.sapi_filter_choice = wx.Choice(
            voice_box, choices=SAPI_FILTERS, name="ตัวกรองเสียง SAPI5"
        )
        self.sapi_filter_choice.SetSelection(0)
        self.sapi_filter_choice.Bind(wx.EVT_CHOICE, self.on_sapi_filter_changed)
        self.sapi_filter_choice.Enable(SELECTABLE_ENGINES[0] == "sapi")

        voice_lbl = wx.StaticText(voice_box, label="เสียงอ่านหลัก (&V):")
        self.voice_choice = wx.Choice(voice_box, name="เสียงอ่านหลัก")
        self.voice_choice.Bind(wx.EVT_CHOICE, self.on_voice_changed)

        device_lbl = wx.StaticText(voice_box, label="อุปกรณ์เสียงออก (&A):")
        self.device_choice = wx.Choice(
            voice_box,
            choices=["ค่าเริ่มต้นของระบบ"] + self.output_devices,
            name="อุปกรณ์เสียงออก",
        )
        self.device_choice.SetSelection(0)
        self.device_choice.Bind(wx.EVT_CHOICE, self.refresh_cfg)

        speed_lbl = wx.StaticText(voice_box, label="ความเร็วในการอ่าน % (&R):")
        self.speed_slider = wx.Slider(
            voice_box, value=100, minValue=50, maxValue=200,
            style=wx.SL_HORIZONTAL | wx.SL_LABELS, name="ความเร็วในการอ่าน",
        )
        self.speed_slider.SetPageSize(10)
        self.speed_slider.Bind(wx.EVT_SLIDER, self.refresh_cfg)

        volume_lbl = wx.StaticText(voice_box, label="ความดังเสียง % (&D):")
        self.volume_slider = wx.Slider(
            voice_box, value=100, minValue=0, maxValue=100,
            style=wx.SL_HORIZONTAL | wx.SL_LABELS, name="ความดังเสียง",
        )
        self.volume_slider.SetPageSize(10)
        self.volume_slider.Bind(wx.EVT_SLIDER, self.refresh_cfg)

        options_lbl = wx.StaticText(voice_box, label="ตัวเลือกเสียง (&O):")
        self.options_list = wx.CheckListBox(
            voice_box,
            choices=[label for label, _ in VOICE_OPTIONS],
            size=(-1, 72),
            name="ตัวเลือกเสียง",
        )
        for i, (_, default) in enumerate(VOICE_OPTIONS):
            self.options_list.Check(i, default)
        self.options_list.SetSelection(0)
        self.options_list.Bind(wx.EVT_CHECKLISTBOX, self.refresh_cfg)

        for lbl, ctrl in (
            (engine_lbl, self.engine_choice),
            (sapi_filter_lbl, self.sapi_filter_choice),
            (voice_lbl, self.voice_choice),
            (device_lbl, self.device_choice),
            (speed_lbl, self.speed_slider),
            (volume_lbl, self.volume_slider),
        ):
            grid.Add(lbl, 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(ctrl, 1, wx.EXPAND)
        grid.Add(options_lbl, 0, wx.ALIGN_TOP | wx.TOP, 3)
        grid.Add(self.options_list, 1, wx.EXPAND)

        voice_sizer.Add(grid, 0, wx.EXPAND | wx.ALL, 8)
        main_sizer.Add(voice_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        # --- ส่วนที่ 3: เลือกหมวดข้อความที่จะให้อ่าน (custom checkbox) ---
        filter_box = wx.StaticBox(panel, label="หมวดข้อความที่จะให้อ่านออกเสียง")
        filter_sizer = wx.StaticBoxSizer(filter_box, wx.VERTICAL)

        types_lbl = wx.StaticText(filter_box, label="เลือกหมวดที่จะอ่าน (&C):")
        self.types_list = wx.CheckListBox(
            filter_box,
            choices=[label for _, label, _ in CONTENT_TYPES],
            size=(-1, 90),
            name="เลือกหมวดที่จะอ่าน",
        )
        for i, (_, _, default) in enumerate(CONTENT_TYPES):
            self.types_list.Check(i, default)
        self.types_list.SetSelection(0)
        self.types_list.Bind(wx.EVT_CHECKLISTBOX, self.refresh_cfg)

        filter_sizer.Add(types_lbl, 0, wx.ALL, 5)
        filter_sizer.Add(self.types_list, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        main_sizer.Add(filter_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        # --- ส่วนที่ 4: ปุ่มควบคุม ---
        self.start_btn = wx.Button(panel, label="เริ่มอ่านแชท (Alt+S)")
        self.stop_btn = wx.Button(panel, label="หยุดทำงาน (Alt+X)")
        self.test_btn = wx.Button(panel, label="ทดสอบเสียง (Alt+T)")
        self.skip_btn = wx.Button(panel, label="ข้ามข้อความ (Alt+K)")
        self.show_btn = wx.Button(panel, label="เปิดหน้าต่างแสดงข้อความ (Alt+W)")
        self.stop_btn.Disable()

        self.start_btn.Bind(wx.EVT_BUTTON, self.on_start)
        self.stop_btn.Bind(wx.EVT_BUTTON, self.on_stop)
        self.test_btn.Bind(wx.EVT_BUTTON, self.on_test_voice)
        self.skip_btn.Bind(wx.EVT_BUTTON, self.on_skip)
        self.show_btn.Bind(wx.EVT_BUTTON, self.on_show_display)

        row1 = wx.BoxSizer(wx.HORIZONTAL)
        row1.Add(self.start_btn, 1, wx.EXPAND | wx.RIGHT, 5)
        row1.Add(self.stop_btn, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 5)
        row1.Add(self.test_btn, 1, wx.EXPAND | wx.LEFT, 5)
        row2 = wx.BoxSizer(wx.HORIZONTAL)
        row2.Add(self.skip_btn, 1, wx.EXPAND | wx.RIGHT, 5)
        row2.Add(self.show_btn, 2, wx.EXPAND | wx.LEFT, 5)
        main_sizer.Add(row1, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        main_sizer.Add(row2, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        # --- ส่วนที่ 5: กล่องแสดงสถานะ (Log) ---
        log_lbl = wx.StaticText(panel, label="บันทึกการทำงาน (&L):")
        self.log_text = wx.TextCtrl(
            panel,
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2,
            name="บันทึกการทำงาน",
        )
        main_sizer.Add(log_lbl, 0, wx.LEFT | wx.RIGHT, 10)
        main_sizer.Add(self.log_text, 1, wx.EXPAND | wx.ALL, 10)

        panel.SetSizer(main_sizer)

    def setup_accelerators(self):
        ids = {k: wx.NewIdRef() for k in ("start", "stop", "test", "skip", "show")}
        self.Bind(wx.EVT_MENU, self.on_start, id=ids["start"])
        self.Bind(wx.EVT_MENU, self.on_stop, id=ids["stop"])
        self.Bind(wx.EVT_MENU, self.on_test_voice, id=ids["test"])
        self.Bind(wx.EVT_MENU, self.on_skip, id=ids["skip"])
        self.Bind(wx.EVT_MENU, self.on_show_display, id=ids["show"])
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_ALT, ord("S"), ids["start"]),
            (wx.ACCEL_ALT, ord("X"), ids["stop"]),
            (wx.ACCEL_ALT, ord("T"), ids["test"]),
            (wx.ACCEL_ALT, ord("K"), ids["skip"]),
            (wx.ACCEL_ALT, ord("W"), ids["show"]),
        ]))

    # ------------------------------------------------------------------
    # Log / Config
    # ------------------------------------------------------------------
    def log(self, message):
        wx.CallAfter(self._append_log, message)

    def _append_log(self, message):
        if self.log_text:
            self.log_text.AppendText(message + "\n")

    def current_engine(self):
        idx = self.engine_choice.GetSelection()
        if 0 <= idx < len(SELECTABLE_ENGINES):
            return SELECTABLE_ENGINES[idx]
        return "edge"

    def refresh_cfg(self, event=None):
        """สรุปค่าจากหน้าจอเก็บไว้ใน dict ให้ thread อื่นอ่าน (ห้ามแตะ GUI จาก thread อื่น)"""
        sel = self.voice_choice.GetSelection()
        voice = self.voice_choice.GetString(sel) if sel != wx.NOT_FOUND else ""
        random_on = self.options_list.IsChecked(OPT_RANDOM)

        # ถ้าสุ่มเสียงอยู่ ช่องเลือกเสียงจะไม่มีผล จึงปิดไว้
        self.voice_choice.Enable(not random_on)

        self.cfg = {
            "engine": self.current_engine(),
            "voice": voice,
            "random": random_on,
            "fallback": self.options_list.IsChecked(OPT_FALLBACK),
            "alerts": self.options_list.IsChecked(OPT_ALERTS),
            "device": (
                self.device_choice.GetStringSelection()
                if self.device_choice.GetSelection() > 0
                else ""
            ),
            "speed": self.speed_slider.GetValue(),
            "volume": self.volume_slider.GetValue(),
            "types": {
                key: self.types_list.IsChecked(i)
                for i, (key, _, _) in enumerate(CONTENT_TYPES)
            },
        }
        self.save_settings()
        if event is not None:
            event.Skip()

    def on_voice_changed(self, event):
        sel = self.voice_choice.GetSelection()
        if sel != wx.NOT_FOUND:
            self.pref_voice[self.current_engine()] = self.voice_choice.GetString(sel)
        self.refresh_cfg(event)

    def apply_sapi_filter(self):
        mode = self.sapi_filter_choice.GetSelection()
        self.sapi_voices = filter_sapi_voices(self.sapi_all, mode)

    def on_sapi_filter_changed(self, event):
        self.apply_sapi_filter()
        self.populate_voices(keep=self.voice_choice.GetStringSelection())
        self.refresh_cfg()
        self.log(
            f"ตัวกรอง SAPI5: เหลือ {len(self.sapi_voices)} จาก {len(self.sapi_all)} เสียง"
        )
        event.Skip()

    def on_engine_changed(self, event):
        self.sapi_filter_choice.Enable(self.current_engine() == "sapi")
        self.populate_voices()
        self.refresh_cfg()
        event.Skip()

    def populate_voices(self, keep=None):
        engine = self.current_engine()
        if engine == "sapi":
            voices = self.sapi_voices
        elif engine == "gtts":
            voices = GTTS_VOICES
        else:
            voices = self.edge_voices
        self.voice_choice.Set(list(voices))
        if not voices:
            return
        wanted = keep or self.pref_voice.get(engine)
        if wanted and wanted in voices:
            self.voice_choice.SetSelection(voices.index(wanted))
        elif engine == "edge" and DEFAULT_EDGE_VOICE in voices:
            self.voice_choice.SetSelection(voices.index(DEFAULT_EDGE_VOICE))
        else:
            self.voice_choice.SetSelection(0)

    def list_output_devices(self):
        try:
            from pygame._sdl2 import audio as sdl2_audio

            return list(sdl2_audio.get_audio_device_names(False))
        except Exception as e:
            print(f"ดึงรายชื่ออุปกรณ์เสียงไม่สำเร็จ: {e}")
            return []

    def log_alert_sounds(self):
        found = [k for k in ALERT_KEYS if find_alert_sound(k)]
        missing = [k for k in ALERT_KEYS if k not in found]
        if found:
            self.log("พบไฟล์เสียงเตือน: " + ", ".join(found))
        if missing:
            self.log(
                "ไม่พบไฟล์เสียงเตือน (จะข้ามไป): " + ", ".join(missing)
                + " — วางไฟล์ในโฟลเดอร์ sounds"
            )

    def check_edge_tts_version(self):
        ver = getattr(edge_tts, "__version__", "ไม่ทราบ")
        self.log(f"edge-tts เวอร์ชันที่ใช้อยู่: {ver}")
        nums = tuple(int(x) for x in re.findall(r"\d+", str(ver))[:3])
        if nums and nums < EDGE_TTS_MIN_VERSION:
            need = ".".join(map(str, EDGE_TTS_MIN_VERSION))
            self.log(
                "คำเตือน: edge-tts เวอร์ชันนี้เก่าเกินไป Microsoft เปลี่ยนระบบยืนยันตัวตนแล้ว "
                f'Edge จะใช้ไม่ได้ ให้อัปเดตด้วย: pip install -U "edge-tts>={need}"'
            )

    def extract_video_id(self, url):
        patterns = [
            r"(?:v=|\/live\/|youtu\.be\/|\/shorts\/)([0-9A-Za-z_-]{11})",
            r"^([0-9A-Za-z_-]{11})$",
        ]
        for p in patterns:
            match = re.search(p, url.strip())
            if match:
                return match.group(1)
        return None

    # ------------------------------------------------------------------
    # โหลดรายชื่อเสียง
    # ------------------------------------------------------------------
    def load_voices_thread(self):
        # SAPI5 (ออฟไลน์ เร็ว) โหลดก่อน
        if SAPI_AVAILABLE:
            try:
                pythoncom.CoInitialize()
                try:
                    sp = win32com.client.Dispatch("SAPI.SpVoice")
                    tokens = sp.GetVoices()
                    names = [tokens.Item(i).GetDescription() for i in range(tokens.Count)]
                finally:
                    pythoncom.CoUninitialize()
                self.sapi_all = names
                self.log(f"พบเสียง SAPI5 ในเครื่อง {len(names)} เสียง")
            except Exception as e:
                self.log(f"โหลดรายชื่อเสียง SAPI5 ไม่สำเร็จ: {e}")

        # Edge TTS (ต้องใช้อินเทอร์เน็ต)
        try:
            loop = asyncio.new_event_loop()
            try:
                voices = loop.run_until_complete(edge_tts.list_voices())
            finally:
                loop.close()

            filtered = [
                v["ShortName"]
                for v in voices
                if v["Locale"].startswith("th-TH") or "Multilingual" in v["ShortName"]
            ]
            if filtered:
                self.edge_voices = sorted(filtered)
                self.log(f"โหลดรายชื่อเสียง Edge สำเร็จ ({len(self.edge_voices)} เสียง)")
        except Exception as e:
            self.log(f"โหลดรายชื่อเสียง Edge ไม่สำเร็จ (ใช้เสียงพื้นฐานแทน): {e}")

        wx.CallAfter(self._update_voice_list)

    def _update_voice_list(self):
        self.apply_sapi_filter()
        if SAPI_AVAILABLE and self.sapi_all:
            self.log(f"SAPI5 หลังกรอง: {len(self.sapi_voices)} จาก {len(self.sapi_all)} เสียง")
        self.populate_voices()
        self.refresh_cfg()

    # ------------------------------------------------------------------
    # ปุ่มต่าง ๆ
    # ------------------------------------------------------------------
    def on_show_display(self, event=None):
        self.display.Show()
        self.display.Iconize(False)
        self.display.Raise()

    def on_skip(self, event=None):
        self.skip_event.set()
        self.log("ข้ามข้อความปัจจุบัน")

    def on_test_voice(self, event):
        sample = "สวัสดีครับ ทดสอบระบบอ่านออกเสียงภาษาไทย"
        self.log(f"กำลังทดสอบเสียง: {sample}")
        item = make_item("test", "ทดสอบเสียง", sample, "ทดสอบ", sample, is_test=True)
        self.speech_queue.put(item)

    def on_start(self, event):
        if self.is_running:
            return

        video_id = self.extract_video_id(self.url_text.GetValue())
        if not video_id:
            wx.MessageBox(
                "กรุณาใส่ลิงก์ YouTube Live หรือรหัส Video ID (11 หลัก) ให้ถูกต้อง",
                "ข้อมูลไม่ถูกต้อง",
                wx.OK | wx.ICON_WARNING,
            )
            self.url_text.SetFocus()
            return

        self.is_running = True
        self.dropped_total = 0
        self.save_settings()
        self.start_btn.Disable()
        self.url_text.Disable()
        self.stop_btn.Enable()
        self.stop_btn.SetFocus()

        self.log(f"กำลังเชื่อมต่อกับแชทของ Video ID: {video_id} ...")
        threading.Thread(target=self.chat_listener_thread, args=(video_id,), daemon=True).start()

    def on_stop(self, event=None):
        if not self.is_running:
            return

        self.is_running = False
        self.speech_queue.clear()
        self._drain_play_queue()
        try:
            pygame.mixer.music.stop()
        except Exception:
            pass

        wx.CallAfter(self._reset_ui_stopped)
        self.log("หยุดการทำงานแล้ว")

    def _reset_ui_stopped(self):
        self.start_btn.Enable()
        self.url_text.Enable()
        self.stop_btn.Disable()
        self.start_btn.SetFocus()

    def _drain_play_queue(self):
        while True:
            try:
                prep = self.play_queue.get_nowait()
            except queue.Empty:
                break
            self._discard_prepared(prep)

    def _discard_prepared(self, prep):
        if prep and prep.get("path"):
            self._remove_quietly(prep["path"])

    # ------------------------------------------------------------------
    # ตัวดึงแชทสด (เชื่อมต่อใหม่อัตโนมัติเมื่อหลุด)
    # ------------------------------------------------------------------
    def _sleep_while_running(self, seconds):
        end = time.time() + seconds
        while self.is_running and time.time() < end:
            time.sleep(0.25)

    def chat_listener_thread(self, video_id):
        seen_ids = deque(maxlen=500)
        seen_set = set()
        attempt = 0
        fatal = (
            pytchat_exc.ChatDataFinished,
            pytchat_exc.InvalidVideoIdException,
            pytchat_exc.NoContents,
            pytchat_exc.NoContinuation,
        )

        while self.is_running:
            chat = None
            try:
                chat = pytchat.create(video_id=video_id, interruptable=False)
                if attempt:
                    self.log("เชื่อมต่อแชทใหม่สำเร็จ")
                else:
                    self.log("เชื่อมต่อแชทสำเร็จ! กำลังรอรับข้อความ...")
                attempt = 0

                while self.is_running and chat.is_alive():
                    for c in chat.get().sync_items():
                        if not self.is_running:
                            break
                        cid = getattr(c, "id", None)
                        if cid in seen_set:
                            continue  # ข้อความซ้ำหลังเชื่อมต่อใหม่
                        if len(seen_ids) == seen_ids.maxlen:
                            seen_set.discard(seen_ids[0])
                        seen_ids.append(cid)
                        seen_set.add(cid)
                        self.handle_chat_item(c)
                    time.sleep(0.5)

                if not self.is_running:
                    break
                chat.raise_for_status()
                self.log("การเชื่อมต่อแชทถูกตัด")
                break

            except fatal as e:
                self.log(f"ไลฟ์สดจบลงแล้ว ยังไม่เริ่ม หรือรหัสวิดีโอไม่ถูกต้อง ({type(e).__name__})")
                break
            except Exception as e:
                if not self.is_running:
                    break
                attempt += 1
                if attempt > len(RECONNECT_DELAYS):
                    self.log(f"เชื่อมต่อแชทไม่สำเร็จหลังลองหลายครั้ง: {type(e).__name__}: {e}")
                    break
                delay = RECONNECT_DELAYS[attempt - 1]
                self.log(
                    f"การเชื่อมต่อแชทหลุด ({type(e).__name__}) "
                    f"จะลองใหม่ใน {delay} วินาที (ครั้งที่ {attempt}/{len(RECONNECT_DELAYS)})"
                )
                self._sleep_while_running(delay)
            finally:
                if chat is not None:
                    try:
                        chat.terminate()
                    except Exception:
                        pass

        if self.is_running:
            self.on_stop()

    def handle_chat_item(self, c):
        types = self.cfg.get("types", {})
        msg_type = c.type
        author_raw = str(c.author.name or "")
        msg_raw = str(c.message or "")
        author = clean_text_for_tts(author_raw)
        msg = clean_text_for_tts(msg_raw)
        amount = getattr(c, "amountString", "") or ""

        badges = []
        if getattr(c.author, "isChatOwner", False):
            badges.append("เจ้าของช่อง")
        if getattr(c.author, "isChatModerator", False):
            badges.append("มอดเดอเรเตอร์")
        if getattr(c.author, "isChatSponsor", False):
            badges.append("สมาชิก")

        kind = None
        tag = ""
        speech = None

        if msg_type == "textMessage" and types.get("normal"):
            if msg:
                kind, tag = "normal", ""
                speech = f"{author} พูดว่า {msg}"
        elif msg_type == "superChat" and types.get("superchat"):
            kind, tag = "superchat", f"Super Chat {amount}".strip()
            speech = f"ขอบคุณคุณ {author} สำหรับซุปเปอร์แชท {amount} ครับ {msg}"
        elif msg_type == "superSticker" and types.get("sticker"):
            kind, tag = "supersticker", f"Super Sticker {amount}".strip()
            speech = f"ขอบคุณคุณ {author} สำหรับซุปเปอร์สติกเกอร์ {amount} ครับ"
        elif msg_type == "newSponsor" and types.get("member"):
            kind, tag = "membership", "สมาชิกใหม่"
            speech = f"ยินดีต้อนรับคุณ {author} สู่การเป็นสมาชิกใหม่ครับ {msg}"

        if not speech:
            return
        clean_speech = clean_text_for_tts(speech)
        if not clean_speech:
            return

        tag = " · ".join([t for t in [tag] + badges if t])
        self.log(f"[{msg_type}] {clean_speech}")
        item = make_item(kind, author_raw, msg_raw, tag, clean_speech)
        dropped = self.speech_queue.put(item)
        if dropped:
            self.dropped_total += dropped
            wx.CallAfter(self.display.refresh_status)

    # ------------------------------------------------------------------
    # สังเคราะห์เสียง (synth_worker) : เตรียมไฟล์เสียงของข้อความถัดไปไว้ล่วงหน้า
    # ------------------------------------------------------------------
    async def _edge_save_audio(self, text, voice, out_path, rate="+0%"):
        communicate = edge_tts.Communicate(text, voice, rate=rate)
        audio_bytes = bytearray()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_bytes.extend(chunk["data"])
        if len(audio_bytes) == 0:
            raise RuntimeError("ได้รับข้อมูลเสียงว่างเปล่าจากเซิร์ฟเวอร์")
        with open(out_path, "wb") as f:
            f.write(audio_bytes)

    def _new_temp_path(self):
        return os.path.join(
            tempfile.gettempdir(),
            f"yt_tts_{os.getpid()}_{random.randint(100000, 999999)}.mp3",
        )

    def _edge_is_bad(self, voice):
        t = self.edge_bad.get(voice)
        return t is not None and (time.time() - t) < EDGE_BAD_SECONDS

    def _edge_mark_bad(self, voice):
        if not self._edge_is_bad(voice):
            self.log(f"พักเสียง {voice} ชั่วคราว {EDGE_BAD_SECONDS // 60} นาที เพราะเซิร์ฟเวอร์ไม่ตอบ")
        self.edge_bad[voice] = time.time()

    def _synth_edge(self, text, cfg, primary, is_test):
        """คืน (path, ชื่อเสียง) หรือ None"""
        voices = [v for v in self.edge_voices if not self._edge_is_bad(v)]
        if primary and cfg["random"] and voices:
            voice = random.choice(voices)
        elif cfg["voice"] in self.edge_voices and cfg["engine"] == "edge":
            voice = cfg["voice"]
        else:
            voice = DEFAULT_EDGE_VOICE

        rate = f"{cfg['speed'] - 100:+d}%"  # 50..200% -> -50%..+100%

        # ลองเสียงที่เลือกก่อน แล้วค่อยลองเสียงไทยตัวอื่น (บางครั้งเซิร์ฟเวอร์ล้มเฉพาะบางเสียง)
        candidates = [voice]
        for fallback_voice in (DEFAULT_EDGE_VOICE, "th-TH-PremwadeeNeural"):
            if fallback_voice not in candidates:
                candidates.append(fallback_voice)
        usable = [v for v in candidates if not self._edge_is_bad(v)]
        candidates = usable or candidates

        loop = self.edge_loop
        temp_file = self._new_temp_path()
        for idx, v in enumerate(candidates):
            saved = False
            no_audio = False
            retries = EDGE_RETRIES if idx == 0 else 1
            for attempt in range(1, retries + 1):
                if not (self.is_running or is_test):
                    self._remove_quietly(temp_file)
                    return None
                try:
                    loop.run_until_complete(self._edge_save_audio(text, v, temp_file, rate))
                    saved = True
                    break
                except edge_tts.exceptions.NoAudioReceived as e:
                    no_audio = True
                    self.log(
                        f"Edge TTS ({v}) ไม่ได้รับเสียงจากเซิร์ฟเวอร์ "
                        f"(ครั้งที่ {attempt}/{retries}): {e}"
                    )
                    if attempt < retries:
                        time.sleep(0.8 * attempt)
                except Exception as e:
                    self.log(f"Edge TTS ({v}) ขัดข้อง: {type(e).__name__}: {e}")
                    break
            if not saved:
                if no_audio:  # พักเฉพาะกรณีเซิร์ฟเวอร์เงียบ ไม่ใช่เน็ตหลุด
                    self._edge_mark_bad(v)
                continue
            if os.path.exists(temp_file) and os.path.getsize(temp_file) > 0:
                return temp_file, v

        self._remove_quietly(temp_file)
        if is_test:
            self._edge_probe(loop)
        return None

    def _edge_probe(self, loop):
        """ทดสอบด้วยเสียงอังกฤษ เพื่อแยกว่าปัญหาอยู่ที่เสียงไทยหรือที่การเชื่อมต่อ"""
        path = self._new_temp_path()
        try:
            loop.run_until_complete(self._edge_save_audio("test", "en-US-AriaNeural", path))
            self.log("ผลตรวจ Edge: เสียงอังกฤษใช้ได้ แปลว่าการเชื่อมต่อปกติ ปัญหาอยู่ที่เสียงไทย")
        except Exception as e:
            self.log(
                f"ผลตรวจ Edge: เสียงอังกฤษก็ล้ม ({type(e).__name__}: {e}) "
                "แปลว่าปัญหาอยู่ที่การเชื่อมต่อหรือฝั่งบริการ ไม่ใช่เฉพาะเสียงไทย"
            )
        finally:
            self._remove_quietly(path)

    def _synth_gtts(self, text):
        temp_file = self._new_temp_path()
        try:
            # gTTS ปรับความเร็วได้แค่ปกติ/ช้า (ต่ำกว่า 80% ถือว่าช้า)
            slow = self.cfg["speed"] < 80
            gTTS(text=text, lang="th", slow=slow).save(temp_file)
            if os.path.exists(temp_file) and os.path.getsize(temp_file) > 0:
                return temp_file
        except Exception as e:
            self.log(f"gTTS ขัดข้อง: {e}")
        self._remove_quietly(temp_file)
        return None

    def _pick_sapi_voice(self, cfg, primary):
        voices = self.sapi_voices
        if primary and cfg["random"] and voices:
            return random.choice(voices)
        if cfg["engine"] == "sapi" and cfg["voice"] in voices:
            return cfg["voice"]
        return ""  # ใช้เสียงเริ่มต้นของ Windows

    def prepare(self, item):
        """สร้างเสียงของข้อความ คืน dict ที่ play_worker เล่นต่อได้ (หรือ kind='none' ถ้าไม่มีเสียง)"""
        cfg = self.cfg
        text = item["speech"]
        is_test = item["is_test"]
        base = {"item": item, "kind": "none", "path": None, "label": "", "cfg": cfg}

        if not re.search(r"\w", text):
            self.log("ข้ามข้อความที่ไม่มีตัวอักษรให้อ่าน")
            return base

        primary = cfg["engine"]
        order = [primary]
        if cfg["fallback"]:
            order += [e for e in ("edge", "gtts", "sapi") if e != primary]

        for engine in order:
            if not (self.is_running or is_test):
                return None
            is_primary = engine == primary
            if engine == "edge":
                res = self._synth_edge(text, cfg, is_primary, is_test)
                if res:
                    base.update(kind="file", path=res[0], label=f"Edge TTS ({res[1]})")
                    return base
            elif engine == "gtts":
                path = self._synth_gtts(text)
                if path:
                    base.update(kind="file", path=path, label="gTTS")
                    return base
            elif engine == "sapi" and SAPI_AVAILABLE:
                voice = self._pick_sapi_voice(cfg, is_primary)
                base.update(kind="sapi", voice=voice, label=f"SAPI5 ({voice or 'ค่าเริ่มต้น'})")
                return base

        self.log("ไม่สามารถสร้างเสียงได้จากทุก Engine")
        return base

    def synth_worker(self):
        self.edge_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.edge_loop)
        while True:
            item = self.speech_queue.get(0.5)
            if item is None:
                continue
            if not (self.is_running or item["is_test"]):
                continue
            try:
                prep = self.prepare(item)
            except Exception as e:
                self.log(f"เกิดข้อผิดพลาดขณะสร้างเสียง: {e}")
                continue
            if prep is None:
                continue
            # ส่งต่อให้ตัวเล่น (คิวมีที่ว่าง 1 ช่อง จึงเตรียมไว้ล่วงหน้าได้ 1 ข้อความ)
            while True:
                try:
                    self.play_queue.put(prep, timeout=0.5)
                    break
                except queue.Full:
                    if not (self.is_running or item["is_test"]):
                        self._discard_prepared(prep)
                        break

    # ------------------------------------------------------------------
    # เล่นเสียง (play_worker)
    # ------------------------------------------------------------------
    def _ensure_mixer(self):
        """เปิด mixer ใหม่เมื่อเปลี่ยนอุปกรณ์เสียงออก (เรียกจาก play thread เท่านั้น)"""
        dev = self.cfg.get("device", "")
        if dev == self.mixer_device and pygame.mixer.get_init():
            return
        try:
            pygame.mixer.quit()
        except Exception:
            pass
        try:
            if dev:
                pygame.mixer.init(devicename=dev)
            else:
                pygame.mixer.init()
            if dev != self.mixer_device:
                self.log(f"ใช้อุปกรณ์เสียงออก: {dev or 'ค่าเริ่มต้นของระบบ'}")
        except Exception as e:
            self.log(f"เปิดอุปกรณ์เสียง '{dev}' ไม่สำเร็จ ({e}) ใช้ค่าเริ่มต้นแทน")
            pygame.mixer.init()
        self.mixer_device = dev

    def _should_continue(self, is_test):
        return (self.is_running or is_test) and not self.skip_event.is_set()

    def _sleep_interruptible(self, seconds, is_test):
        end = time.time() + seconds
        while time.time() < end and self._should_continue(is_test):
            time.sleep(0.05)

    def _play_file(self, path, is_test):
        self._ensure_mixer()
        pygame.mixer.music.load(path)
        pygame.mixer.music.set_volume(max(0.0, min(1.0, self.cfg["volume"] / 100)))
        pygame.mixer.music.play()
        try:
            while pygame.mixer.music.get_busy() and self._should_continue(is_test):
                time.sleep(0.05)
        finally:
            try:
                pygame.mixer.music.stop()
                pygame.mixer.music.unload()
            except Exception:
                pass

    def _play_alert(self, key, is_test):
        path = find_alert_sound(key)
        if not path:
            return
        try:
            self._play_file(path, is_test)
        except Exception as e:
            self.log(f"เล่นเสียงเตือน {key} ไม่สำเร็จ: {e}")

    def _play_sapi(self, prep, is_test):
        cfg = prep["cfg"]
        voice_name = prep.get("voice", "")
        try:
            sp = win32com.client.Dispatch("SAPI.SpVoice")
            dev = self.cfg.get("device", "")
            if dev:
                outs = sp.GetAudioOutputs()
                for i in range(outs.Count):
                    out = outs.Item(i)
                    desc = out.GetDescription().lower()
                    if dev.lower() in desc or desc in dev.lower():
                        sp.AudioOutput = out
                        break
                else:
                    if not self._sapi_dev_warned:
                        self._sapi_dev_warned = True
                        self.log("SAPI5: ไม่พบอุปกรณ์ที่ชื่อตรงกัน ใช้อุปกรณ์เริ่มต้นของระบบแทน")
            speed = cfg["speed"]
            # SAPI Rate: -10..10 (100% = 0) ; Volume: 0..100
            rate = int(round((speed - 100) / 10)) if speed >= 100 else int(round((speed - 100) / 5))
            sp.Rate = max(-10, min(10, rate))
            sp.Volume = max(0, min(100, self.cfg["volume"]))
            if voice_name:
                tokens = sp.GetVoices()
                for i in range(tokens.Count):
                    token = tokens.Item(i)
                    if token.GetDescription() == voice_name:
                        sp.Voice = token
                        break

            sp.Speak(prep["item"]["speech"], 1)  # SVSFlagsAsync
            while not sp.WaitUntilDone(100):
                if not self._should_continue(is_test):
                    sp.Speak("", 3)  # Async + PurgeBeforeSpeak = หยุดทันที
                    break
        except Exception as e:
            self.log(f"SAPI5 ขัดข้อง: {e}")

    def play(self, prep):
        item = prep["item"]
        is_test = item["is_test"]
        self.skip_event.clear()
        wx.CallAfter(self.display.show_item, item)
        wx.CallAfter(self.notify_attention, item)
        try:
            if item["alert"] and self.cfg.get("alerts"):
                self._play_alert(item["alert"], is_test)
                if prep["kind"] != "none":
                    self._sleep_interruptible(ALERT_GAP, is_test)
            if not self._should_continue(is_test):
                return
            if prep["kind"] == "file":
                if is_test:
                    self.log(f"กำลังเล่นเสียงทดสอบผ่าน: {prep['label']}")
                self._play_file(prep["path"], is_test)
            elif prep["kind"] == "sapi":
                if is_test:
                    self.log(f"กำลังเล่นเสียงทดสอบผ่าน: {prep['label']}")
                self._play_sapi(prep, is_test)
        finally:
            self._discard_prepared(prep)
            wx.CallAfter(self.display.set_finished)

    def notify_attention(self, item):
        """กะพริบแถบงานเมื่อมี Super Chat / สมาชิกใหม่ ระหว่างที่หน้าต่างถูกย่อไว้"""
        if not item["alert"]:
            return
        for win in (self.display, self):
            try:
                if win.IsShown() and (win.IsIconized() or not win.IsActive()):
                    win.RequestUserAttention()
            except Exception:
                pass

    def play_worker(self):
        if SAPI_AVAILABLE:
            pythoncom.CoInitialize()
        while True:
            try:
                prep = self.play_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            item = prep["item"]
            try:
                if self.is_running or item["is_test"]:
                    self.play(prep)
                else:
                    self._discard_prepared(prep)
            except Exception as e:
                self.log(f"เกิดข้อผิดพลาดขณะเล่นเสียง: {e}")

    @staticmethod
    def _remove_quietly(path):
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except Exception:
            pass

    def on_close(self, event):
        self.is_running = False
        self.save_settings()
        try:
            pygame.mixer.music.stop()
            pygame.mixer.quit()
        except Exception:
            pass
        try:
            self.display.closing_for_real = True
            self.display.Close()
            self.display.Destroy()
        except Exception:
            pass
        self.Destroy()


if __name__ == "__main__":
    app = wx.App(False)
    app.SetAppName("yt_tts")
    frame = YouTubeTTSFrame()
    frame.Show()
    app.MainLoop()
