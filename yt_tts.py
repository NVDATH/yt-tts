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
import shutil
import subprocess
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

# macOS: ใช้คำสั่ง `say` ของระบบเป็นเสียงในเครื่อง (แทน SAPI5)
IS_MAC = sys.platform == "darwin"
SAY_AVAILABLE = IS_MAC and shutil.which("say") is not None

APP_VERSION = "0.2.1"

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
    "say": "เสียงในเครื่อง macOS (say)",
}
SELECTABLE_ENGINES = (
    ["edge", "gtts"]
    + (["sapi"] if SAPI_AVAILABLE else [])
    + (["say"] if SAY_AVAILABLE else [])
)
GTTS_VOICES = ["ภาษาไทย (th)"]  # gTTS ไม่มีให้เลือกเสียง มีแค่ภาษา

# หมวดข้อความ: (รหัสภายใน, ป้ายที่แสดง, ค่าเริ่มต้น)
CONTENT_TYPES = [
    ("normal", "ข้อความแชทปกติ (Normal Chat)", False),
    ("superchat", "Super Chat (โดเนทข้อความ)", True),
    ("sticker", "Super Sticker (โดเนทสติกเกอร์)", True),
    ("member", "New Member / Milestone (สมัครสมาชิกใหม่)", True),
]

# ตัวเลือกเสียง: (ป้ายที่แสดง, ค่าเริ่มต้น)
OPT_RANDOM, OPT_FALLBACK = 0, 1
VOICE_OPTIONS = [
    ("สุ่มเสียงอัตโนมัติ (จากเสียงของ Engine ที่เลือก)", False),
    ("ใช้เสียงสำรองอัตโนมัติหากเสียงหลักขัดข้อง (Edge, gTTS, SAPI5)", True),
]

ALERT_TEST_LABELS = [
    ("สมาชิกใหม่ (membership)", "membership", "สมาชิกใหม่", "ยินดีต้อนรับคุณ ผู้ทดสอบ สู่การเป็นสมาชิกใหม่ครับ"),
    ("Super Chat (superchat)", "superchat", "Super Chat ฿50", "ขอบคุณคุณ ผู้ทดสอบ สำหรับซุปเปอร์แชท 50 บาท ครับ"),
    ("Super Sticker (supersticker)", "supersticker", "Super Sticker ฿20", "ขอบคุณคุณ ผู้ทดสอบ สำหรับซุปเปอร์สติกเกอร์ ครับ"),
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
def shortcut(key):
    """ข้อความคีย์ลัดตามระบบ: Windows = Alt+S, macOS = ⇧⌘S"""
    return f"⇧⌘{key}" if IS_MAC else f"Alt+{key}"


def ctrl_shortcut(key):
    return f"⌘{key}" if IS_MAC else f"Ctrl+{key}"


SAY_LINE = re.compile(r"^(.+?)\s+([a-z]{2,3}_[A-Za-z0-9]{2,3})\s+#")


def parse_say_voices(text):
    """แปลงผลลัพธ์ของ `say -v ?` เป็นรายการ (ชื่อเสียง, locale) โดยให้เสียงไทยมาก่อน"""
    voices = []
    for line in text.splitlines():
        m = SAY_LINE.match(line)
        if m:
            voices.append((m.group(1).strip(), m.group(2)))
    voices.sort(key=lambda v: (not v[1].lower().startswith("th"), v[0].lower()))
    return voices


def list_say_voices():
    try:
        out = subprocess.run(
            ["say", "-v", "?"], capture_output=True, text=True, timeout=15
        ).stdout
    except Exception:
        return []
    return parse_say_voices(out)


def sound_dirs():
    """โฟลเดอร์ที่จะหาไฟล์เสียงเตือน เรียงตามลำดับความสำคัญ:
    1) โฟลเดอร์ sounds ในโฟลเดอร์ข้อมูลผู้ใช้ (แก้ไขได้โดยไม่ต้อง build ใหม่ ใช้ได้ทั้ง Windows/macOS)
    2) โฟลเดอร์ sounds ข้างไฟล์ .exe  3) โฟลเดอร์ที่ฝังไว้ในตัวโปรแกรม"""
    dirs = []
    try:
        dirs.append(os.path.join(wx.StandardPaths.Get().GetUserDataDir(), "sounds"))
    except Exception:
        pass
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


# อีโมจิ/สัญลักษณ์ที่ TTS อ่านไม่ได้หรืออ่านแปลก ๆ (ไม่แตะอักษรไทย ตัวเลข หรือสกุลเงิน)
EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u25A0-\u25FF\u2600-\u27BF"
    "\u2900-\u297F\u2B00-\u2BFF\u00A9\u00AE\u2122\u203C\u2049\u3030\u303D\u3297\u3299"
    "\uFE0F\u200D\u20E3]"
)
# รหัสอีโมจิกำหนดเองของ YouTube เช่น :face-blue-smiling: (ต้องขึ้นต้นด้วยตัวอักษร จึงไม่ชนกับเวลา 10:30:45)
SHORTCODE_RE = re.compile(r":[^\W\d][\w\-]{0,40}:")


def speakable_text(text):
    """ข้อความที่ 'อ่านออกเสียงได้จริง' : ตัดอีโมจิ รหัสอีโมจิ และสัญลักษณ์ออก
    ถ้าไม่เหลือตัวอักษรหรือตัวเลขเลย (เช่น มีแต่อีโมจิ) จะคืนค่าว่าง"""
    t = SHORTCODE_RE.sub(" ", str(text or ""))
    t = EMOJI_RE.sub(" ", t)
    t = clean_text_for_tts(t)
    return t if re.search(r"\w", t) else ""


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
# แม่แบบข้อความที่จะอ่าน (Speak template)
# ------------------------------------------------------------------------------
# ตัวแปรที่ใช้ได้ในแม่แบบ: {author} ชื่อผู้ส่ง · {message} ข้อความ · {amount} ยอดเงิน · {role} สถานะผู้ส่ง
TEMPLATE_KINDS = [
    ("normal", "ข้อความแชทปกติ"),
    ("superchat", "Super Chat"),
    ("supersticker", "Super Sticker"),
    ("membership", "สมาชิกใหม่"),
]
TEMPLATE_DEFAULTS = {
    "normal": "{author} พูดว่า {message}",
    "superchat": "ขอบคุณคุณ {author} สำหรับซุปเปอร์แชท {amount} ครับ {message}",
    "supersticker": "ขอบคุณคุณ {author} สำหรับซุปเปอร์สติกเกอร์ {amount} ครับ",
    "membership": "ยินดีต้อนรับคุณ {author} สู่การเป็นสมาชิกใหม่ครับ {message}",
}
# ข้อมูลตัวอย่างสำหรับช่อง preview และปุ่มทดสอบอ่าน
SAMPLE_AUTHOR = "สมชาย ใจดี"
SAMPLE_ROLE = "สมาชิก"
TEMPLATE_SAMPLES = {
    "normal": {"message": "สวัสดีครับ ขอให้ไลฟ์สนุกนะ", "amount": "", "tag": ""},
    "superchat": {"message": "ขอให้ไลฟ์สนุกนะครับ", "amount": "฿50", "tag": "Super Chat ฿50"},
    "supersticker": {"message": "", "amount": "฿50", "tag": "Super Sticker ฿50"},
    "membership": {"message": "", "amount": "", "tag": "สมาชิกใหม่"},
}
TEMPLATE_EMPTY_NOTE = "(ว่าง: ข้อความประเภทนี้จะแสดงบนหน้าจอเท่านั้น ไม่อ่านออกเสียง)"


_VAR_RE = re.compile(r"\{(\w+)\}")
_TOKEN_RE = re.compile(r"\[([^\[\]]*)\]|\{(\w+)\}")


def render_template(template, values):
    """แทนที่ {ชื่อตัวแปร} ในแม่แบบ แล้วทำความสะอาดข้อความสำหรับ TTS

    - กลุ่มทางเลือก [ ... ] : อ่านเฉพาะเมื่อตัวแปรทุกตัวในกลุ่มนั้นมีค่า
      เช่น "{author} [พูดว่า {message}]" ถ้าไม่มีข้อความ จะเหลือแค่ชื่อ ไม่อ่านคำว่า "พูดว่า" ค้างไว้
    - ใช้ regex สแกนครั้งเดียว (ไม่ใช้ str.format) ค่าที่แทนเข้าไปจะไม่ถูกตีความซ้ำ
      ข้อความของผู้ชมที่มี {author} หรือ [ ] จึงไม่มีผลกับแม่แบบ
    - ตัวแปรที่ไม่รู้จักจะคงไว้ตามเดิม (จะเห็นในช่อง preview)"""

    def var(name, whole):
        return str(values.get(name, whole))

    def fill(text):
        return _VAR_RE.sub(lambda m: var(m.group(1), m.group(0)), text)

    def repl(m):
        if m.group(2) is not None:
            return var(m.group(2), m.group(0))
        inner = m.group(1)
        known = [n for n in _VAR_RE.findall(inner) if n in values]
        if any(not str(values[n]).strip() for n in known):
            return ""
        return fill(inner)

    return clean_text_for_tts(_TOKEN_RE.sub(repl, template or ""))


def sample_values(kind, with_message=True):
    sample = TEMPLATE_SAMPLES[kind]
    return {
        "author": SAMPLE_AUTHOR,
        "message": sample["message"] if with_message else "",
        "amount": sample["amount"],
        "role": SAMPLE_ROLE,
    }


# ------------------------------------------------------------------------------
# แผงแสดงข้อความตัวใหญ่ (อยู่ในหน้าหลัก)
# ------------------------------------------------------------------------------
class DisplayPanel(wx.Panel):
    def __init__(self, parent, owner, settings):
        super().__init__(parent)
        self.owner = owner
        self.reading = False
        self.last_done = None
        self.conn_text = "ยังไม่ได้เริ่ม"
        self.warning = ""
        self.msg_size = int(settings.get("msg_size", 44))

        outer = wx.BoxSizer(wx.VERTICAL)
        self.status = wx.StaticText(self, label="")
        outer.Add(self.status, 0, wx.EXPAND | wx.BOTTOM, 6)

        # การ์ดสี: ป้ายประเภท / ชื่อผู้ส่ง / ข้อความ
        self.card = wx.Panel(self)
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
        outer.Add(self.card, 3, wx.EXPAND)

        hist_lbl = wx.StaticText(self, label="ประวัติข้อความที่อ่านแล้ว (ล่าสุดอยู่บนสุด) (&H):")
        self.history = wx.ListBox(self, name="ประวัติข้อความที่อ่านแล้ว")
        outer.Add(hist_lbl, 0, wx.TOP, 8)
        outer.Add(self.history, 1, wx.EXPAND | wx.TOP, 4)
        self.SetSizer(outer)

        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda e: self.refresh_status(), self.timer)
        self.timer.Start(1000)

        self.show_idle()
        self.refresh_status()

    # --- ขนาดตัวอักษร ---
    def set_size(self, value):
        self.msg_size = max(18, min(140, int(value)))
        self.apply_fonts()

    def change_size(self, delta):
        self.set_size(self.msg_size + delta)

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

    def set_conn(self, text):
        self.conn_text = text
        self.refresh_status()

    def set_warning(self, text):
        self.warning = text
        self.refresh_status()

    def refresh_status(self):
        parts = [self.conn_text]
        if self.reading:
            parts.append("● กำลังอ่านอยู่")
        elif self.last_done:
            parts.append(f"อ่านเสร็จเมื่อ {format_ago(int(time.time() - self.last_done))} ที่แล้ว")
        if self.owner.dropped_total:
            parts.append(f"ข้ามไป {self.owner.dropped_total} ข้อความ (อ่านไม่ทัน)")
        if self.warning:
            parts.append(self.warning)
        self.status.SetLabel(" · ".join(parts))

    def export_settings(self):
        return {"msg_size": self.msg_size}


# ------------------------------------------------------------------------------
# หน้าต่างหลัก
# ------------------------------------------------------------------------------
class YouTubeTTSFrame(wx.Frame):
    def __init__(self):
        super().__init__(None, title=f"YouTube Live TTS Reader {APP_VERSION}", size=(940, 720))
        self.SetMinSize((620, 480))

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
        self.say_voices = []  # macOS: รายชื่อเสียงของคำสั่ง say (เสียงไทยมาก่อน)
        self.say_thai = []  # เฉพาะเสียงไทย ใช้เป็นกลุ่มสำหรับสุ่ม
        self._say_noted = False
        self.pref_voice = {}  # เสียงที่เลือกไว้ของแต่ละเอนจิน
        self.cfg = {}  # ค่าตั้งค่าที่ thread อื่นอ่านได้อย่างปลอดภัย (อัปเดตจาก GUI thread เท่านั้น)
        self._loading = True
        self._closing = False
        self._stop_note = None
        self._sapi_dev_warned = False
        self.edge_loop = None
        self.templates = dict(TEMPLATE_DEFAULTS)  # แม่แบบที่ผู้ใช้ปรับได้ (ต่อประเภทข้อความ)
        self._tpl_updating = False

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
        if not self.apply_geometry(self.settings.get("display", {}).get("geometry")):
            self.Centre()

        self.apply_settings(self.settings)
        self._loading = False
        self.load_template_into_ui()
        self.populate_voices()
        self.refresh_cfg()
        self.check_edge_tts_version()
        self.log_alert_sounds()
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
            geom = None
            if not (self.IsIconized() or self.IsMaximized()):
                pos, size = self.GetPosition(), self.GetSize()
                geom = [pos.x, pos.y, size.width, size.height]
            display = self.display.export_settings()
            display.update(
                topmost=self.topmost_chk.GetValue(),
                flash=self.flash_chk.GetValue(),
                geometry=geom,
            )
            data = {
                "url": self.url_text.GetValue(),
                "engine": self.current_engine(),
                "voices": self.pref_voice,
                "sapi_filter": self.sapi_filter_choice.GetSelection(),
                "options": {
                    "random": self.options_list.IsChecked(OPT_RANDOM),
                    "fallback": self.options_list.IsChecked(OPT_FALLBACK),
                    "alerts": self.alerts_chk.GetValue(),
                },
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
                "templates": self.templates,
                "display": display,
            }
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
            if isinstance(opts, dict):
                random_on, fallback_on, alerts_on = (
                    opts.get("random"), opts.get("fallback"), opts.get("alerts"),
                )
            elif isinstance(opts, list):  # รูปแบบเก่า: [สุ่ม, สำรอง, เสียงเตือน]
                random_on, fallback_on, alerts_on = (list(opts) + [None] * 3)[:3]
            else:
                random_on = fallback_on = alerts_on = None
            if random_on is not None:
                self.options_list.Check(OPT_RANDOM, bool(random_on))
            if fallback_on is not None:
                self.options_list.Check(OPT_FALLBACK, bool(fallback_on))
            if alerts_on is not None:
                self.alerts_chk.SetValue(bool(alerts_on))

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

            tpls = st.get("templates")
            if isinstance(tpls, dict):
                for key in TEMPLATE_DEFAULTS:
                    if isinstance(tpls.get(key), str):
                        self.templates[key] = tpls[key]

            disp = st.get("display")
            if isinstance(disp, dict):
                if isinstance(disp.get("msg_size"), int):
                    self.display.set_size(disp["msg_size"])
                self.topmost_chk.SetValue(bool(disp.get("topmost", False)))
                self.apply_topmost(self.topmost_chk.GetValue())
                self.flash_chk.SetValue(bool(disp.get("flash", True)))
            self.font_slider.SetValue(self.display.msg_size)
        except Exception as e:
            print(f"นำค่าตั้งค่ามาใช้ไม่สำเร็จ: {e}")

    def apply_geometry(self, geom):
        try:
            x, y, w, h = [int(v) for v in geom]
            if wx.Display.GetFromPoint(wx.Point(x + 20, y + 20)) != wx.NOT_FOUND:
                self.SetSize(wx.Rect(x, y, max(w, 620), max(h, 480)))
                return True
        except Exception:
            pass
        return False

    def apply_topmost(self, want):
        has = bool(self.GetWindowStyleFlag() & wx.STAY_ON_TOP)
        if bool(want) != has:
            self.ToggleWindowStyle(wx.STAY_ON_TOP)

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def init_ui(self):
        panel = wx.Panel(self)
        sizer = wx.BoxSizer(wx.VERTICAL)

        # --- แถบบน: URL + เริ่ม/หยุด ---
        top = wx.BoxSizer(wx.HORIZONTAL)
        url_lbl = wx.StaticText(panel, label="YouTube Live &URL หรือ Video ID:")
        self.url_text = wx.TextCtrl(panel, name="YouTube Live URL หรือ Video ID")
        self.url_text.SetHint("วางลิงก์ไลฟ์สดหรือรหัส Video ID 11 หลักที่นี่")
        self.start_btn = wx.Button(panel, label=f"เริ่มอ่านแชท ({shortcut('S')})")
        self.stop_btn = wx.Button(panel, label=f"หยุด ({shortcut('X')})")
        self.stop_btn.Disable()
        self.start_btn.Bind(wx.EVT_BUTTON, self.on_start)
        self.stop_btn.Bind(wx.EVT_BUTTON, self.on_stop)
        top.Add(url_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top.Add(self.url_text, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top.Add(self.start_btn, 0, wx.RIGHT, 6)
        top.Add(self.stop_btn, 0)
        sizer.Add(top, 0, wx.EXPAND | wx.ALL, 10)

        # --- แผงแสดงข้อความ (หน้าหลัก) ---
        self.display = DisplayPanel(panel, self, self.settings.get("display", {}))
        sizer.Add(self.display, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        # --- แถบล่าง ---
        bottom = wx.BoxSizer(wx.HORIZONTAL)
        self.skip_btn = wx.Button(panel, label=f"ข้ามข้อความ ({shortcut('K')})")
        self.smaller_btn = wx.Button(panel, label=f"ตัวอักษรเล็กลง ({ctrl_shortcut('-')})")
        self.bigger_btn = wx.Button(panel, label=f"ตัวอักษรใหญ่ขึ้น ({ctrl_shortcut('+')})")
        self.settings_btn = wx.Button(panel, label=f"ตั้งค่า... ({shortcut('G')})")
        self.skip_btn.Bind(wx.EVT_BUTTON, self.on_skip)
        self.smaller_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_font_delta(-6))
        self.bigger_btn.Bind(wx.EVT_BUTTON, lambda e: self.on_font_delta(+6))
        self.settings_btn.Bind(wx.EVT_BUTTON, self.on_open_settings)
        bottom.Add(self.skip_btn, 0, wx.RIGHT, 6)
        bottom.Add(self.smaller_btn, 0, wx.RIGHT, 6)
        bottom.Add(self.bigger_btn, 0, wx.RIGHT, 6)
        bottom.AddStretchSpacer(1)
        bottom.Add(self.settings_btn, 0)
        sizer.Add(bottom, 0, wx.EXPAND | wx.ALL, 10)

        panel.SetSizer(sizer)
        self.build_settings_dialog()

    # ------------------------------------------------------------------
    # หน้าต่างตั้งค่า (wx.Notebook แยกแท็บตามหมวด)
    # ------------------------------------------------------------------
    def build_settings_dialog(self):
        dlg = wx.Dialog(
            self, title="การตั้งค่า", size=(680, 700),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.settings_dlg = dlg
        nb = wx.Notebook(dlg)
        self.notebook = nb

        def new_page(title):
            page = wx.Panel(nb)
            nb.AddPage(page, title)
            box = wx.BoxSizer(wx.VERTICAL)
            grid = wx.FlexGridSizer(rows=0, cols=2, vgap=8, hgap=10)
            grid.AddGrowableCol(1)
            box.Add(grid, 0, wx.EXPAND | wx.ALL, 12)
            page.SetSizer(box)
            return page, grid, box

        def add_row(grid, label, ctrl, top=False):
            grid.Add(label, 0, wx.ALIGN_TOP | wx.TOP if top else wx.ALIGN_CENTER_VERTICAL, 3 if top else 0)
            grid.Add(ctrl, 1, wx.EXPAND)

        # ---- แท็บ 1: เสียงอ่าน ----
        page, grid, _ = new_page("เสียงอ่าน")
        self.engine_choice = wx.Choice(
            page, choices=[ENGINE_LABELS[e] for e in SELECTABLE_ENGINES], name="เอนจินเสียง"
        )
        self.engine_choice.SetSelection(0)
        self.engine_choice.Bind(wx.EVT_CHOICE, self.on_engine_changed)
        add_row(grid, wx.StaticText(page, label="เอนจินเสียง (&E):"), self.engine_choice)

        self.sapi_filter_choice = wx.Choice(page, choices=SAPI_FILTERS, name="ตัวกรองเสียง SAPI5")
        self.sapi_filter_choice.SetSelection(0)
        self.sapi_filter_choice.Bind(wx.EVT_CHOICE, self.on_sapi_filter_changed)
        self.sapi_filter_choice.Enable(SELECTABLE_ENGINES[0] == "sapi")
        add_row(grid, wx.StaticText(page, label="ตัวกรองเสียง SAPI5 (&F):"), self.sapi_filter_choice)

        self.voice_choice = wx.Choice(page, name="เสียงอ่านหลัก")
        self.voice_choice.Bind(wx.EVT_CHOICE, self.on_voice_changed)
        add_row(grid, wx.StaticText(page, label="เสียงอ่านหลัก (&V):"), self.voice_choice)

        self.speed_slider = wx.Slider(
            page, value=100, minValue=50, maxValue=200,
            style=wx.SL_HORIZONTAL | wx.SL_LABELS, name="ความเร็วในการอ่าน",
        )
        self.speed_slider.SetPageSize(10)
        self.speed_slider.Bind(wx.EVT_SLIDER, self.refresh_cfg)
        add_row(grid, wx.StaticText(page, label="ความเร็วในการอ่าน % (&R):"), self.speed_slider)

        self.volume_slider = wx.Slider(
            page, value=100, minValue=0, maxValue=100,
            style=wx.SL_HORIZONTAL | wx.SL_LABELS, name="ความดังเสียง",
        )
        self.volume_slider.SetPageSize(10)
        self.volume_slider.Bind(wx.EVT_SLIDER, self.refresh_cfg)
        add_row(grid, wx.StaticText(page, label="ความดังเสียง % (&D):"), self.volume_slider)

        self.options_list = wx.CheckListBox(
            page, choices=[label for label, _ in VOICE_OPTIONS], size=(-1, 54), name="ตัวเลือกเสียง"
        )
        for i, (_, default) in enumerate(VOICE_OPTIONS):
            self.options_list.Check(i, default)
        self.options_list.SetSelection(0)
        self.options_list.Bind(wx.EVT_CHECKLISTBOX, self.refresh_cfg)
        add_row(grid, wx.StaticText(page, label="ตัวเลือกเสียง (&O):"), self.options_list, top=True)

        # ---- แท็บ 2: เสียงเตือนและอุปกรณ์ ----
        page, grid, box = new_page("เสียงเตือนและอุปกรณ์")
        self.device_choice = wx.Choice(
            page, choices=["ค่าเริ่มต้นของระบบ"] + self.output_devices, name="อุปกรณ์เสียงออก"
        )
        self.device_choice.SetSelection(0)
        self.device_choice.Bind(wx.EVT_CHOICE, self.refresh_cfg)
        add_row(grid, wx.StaticText(page, label="อุปกรณ์เสียงออก (&A):"), self.device_choice)

        self.alerts_chk = wx.CheckBox(
            page, label="เล่นเสียงเตือนก่อนอ่าน Super Chat / Sticker / สมาชิกใหม่ (&W)"
        )
        self.alerts_chk.SetValue(True)
        self.alerts_chk.Bind(wx.EVT_CHECKBOX, self.refresh_cfg)
        add_row(grid, wx.StaticText(page, label=""), self.alerts_chk)

        self.alert_status = wx.StaticText(page, label="")
        box.Add(self.alert_status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        # ---- แท็บ 3: ข้อความที่จะอ่าน ----
        page, grid, _ = new_page("ข้อความที่จะอ่าน")
        self.types_list = wx.CheckListBox(
            page, choices=[label for _, label, _ in CONTENT_TYPES], size=(-1, 110), name="เลือกหมวดที่จะอ่าน"
        )
        for i, (_, _, default) in enumerate(CONTENT_TYPES):
            self.types_list.Check(i, default)
        self.types_list.SetSelection(0)
        self.types_list.Bind(wx.EVT_CHECKLISTBOX, self.refresh_cfg)
        add_row(grid, wx.StaticText(page, label="เลือกหมวดที่จะอ่าน (&C):"), self.types_list, top=True)

        # ---- แท็บ: รูปแบบการอ่าน (Speak template) ----
        page, grid, box = new_page("รูปแบบการอ่าน")
        self.tpl_kind_choice = wx.Choice(
            page, choices=[label for _, label in TEMPLATE_KINDS], name="ประเภทข้อความที่จะตั้งรูปแบบ"
        )
        self.tpl_kind_choice.SetSelection(0)
        self.tpl_kind_choice.Bind(wx.EVT_CHOICE, self.on_tpl_kind_changed)
        add_row(grid, wx.StaticText(page, label="ประเภทข้อความที่จะตั้งรูปแบบ (&M):"), self.tpl_kind_choice)

        self.tpl_text = wx.TextCtrl(page, name="รูปแบบการอ่าน")
        self.tpl_text.Bind(wx.EVT_TEXT, self.on_tpl_text_changed)
        add_row(grid, wx.StaticText(page, label="รูปแบบการอ่าน (&B):"), self.tpl_text)

        self.tpl_nomsg_chk = wx.CheckBox(
            page, label="ดูตัวอย่างและทดสอบกรณีไม่มีข้อความ เช่น มีแต่อีโมจิ (&U)"
        )
        self.tpl_nomsg_chk.Bind(wx.EVT_CHECKBOX, lambda e: self.update_template_preview())
        add_row(grid, wx.StaticText(page, label=""), self.tpl_nomsg_chk)

        box.Add(
            wx.StaticText(
                page,
                label=(
                    "ตัวแปรที่ใช้ได้: {author} ชื่อผู้ส่ง · {message} ข้อความ · "
                    "{amount} ยอดเงิน (Super Chat/Sticker) · {role} สถานะผู้ส่ง (เจ้าของช่อง/มอดเดอเรเตอร์/สมาชิก)\n"
                    "เว้นว่างไว้ = แสดงบนหน้าจออย่างเดียว ไม่อ่านออกเสียง\n"
                    "ส่วนที่ไม่จำเป็นให้ใส่ใน [ ] เช่น {author} [พูดว่า {message}] "
                    "จะอ่านส่วนในวงเล็บเหลี่ยมเฉพาะเมื่อตัวแปรในนั้นมีค่า"
                ),
            ),
            0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 12,
        )

        box.Add(
            wx.StaticText(page, label="ตัวอย่างข้อความที่จะอ่าน (&P):"),
            0, wx.LEFT | wx.RIGHT, 12,
        )
        # Multiline on purpose: Tab skips a read-only single-line edit. No wrapping, so the text stays one line that scrolls.
        self.tpl_preview = wx.TextCtrl(
            page,
            style=wx.TE_READONLY | wx.TE_MULTILINE | wx.TE_DONTWRAP,
            size=(-1, 54),
            name="ตัวอย่างข้อความที่จะอ่าน",
        )
        box.Add(self.tpl_preview, 0, wx.EXPAND | wx.ALL, 12)

        tpl_btns = wx.BoxSizer(wx.HORIZONTAL)
        self.tpl_test_btn = wx.Button(page, label="ทดสอบอ่านรูปแบบนี้ (&S)")
        self.tpl_reset_btn = wx.Button(page, label="คืนค่าเริ่มต้นของประเภทนี้ (&G)")
        self.tpl_test_btn.Bind(wx.EVT_BUTTON, self.on_tpl_test)
        self.tpl_reset_btn.Bind(wx.EVT_BUTTON, self.on_tpl_reset)
        tpl_btns.Add(self.tpl_test_btn, 0, wx.RIGHT, 8)
        tpl_btns.Add(self.tpl_reset_btn, 0)
        box.Add(tpl_btns, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        # ---- แท็บ 4: การแสดงผล ----
        page, grid, _ = new_page("การแสดงผล")
        self.font_slider = wx.Slider(
            page, value=44, minValue=18, maxValue=140,
            style=wx.SL_HORIZONTAL | wx.SL_LABELS, name="ขนาดตัวอักษรข้อความ",
        )
        self.font_slider.SetPageSize(6)
        self.font_slider.Bind(wx.EVT_SLIDER, self.on_font_slider)
        add_row(grid, wx.StaticText(page, label="ขนาดตัวอักษรข้อความ (&N):"), self.font_slider)

        self.topmost_chk = wx.CheckBox(page, label="ให้หน้าต่างโปรแกรมอยู่บนสุดเสมอ (&T)")
        self.topmost_chk.Bind(wx.EVT_CHECKBOX, self.on_topmost)
        add_row(grid, wx.StaticText(page, label=""), self.topmost_chk)

        self.flash_chk = wx.CheckBox(
            page, label="กะพริบแถบงานเมื่อมี Super Chat / สมาชิกใหม่ ขณะหน้าต่างไม่ได้อยู่ด้านหน้า (&I)"
        )
        self.flash_chk.SetValue(True)
        self.flash_chk.Bind(wx.EVT_CHECKBOX, self.refresh_cfg)
        add_row(grid, wx.StaticText(page, label=""), self.flash_chk)

        # ---- แท็บ 5: วินิจฉัย ----
        page, grid, box = new_page("วินิจฉัย")
        self.test_btn = wx.Button(page, label="ทดสอบเสียงอ่านด้วยการตั้งค่าปัจจุบัน")
        self.test_btn.Bind(wx.EVT_BUTTON, self.on_test_voice)
        add_row(grid, wx.StaticText(page, label="ทดสอบเสียงอ่าน:"), self.test_btn)

        alert_row = wx.BoxSizer(wx.HORIZONTAL)
        self.alert_test_choice = wx.Choice(
            page, choices=[lbl for lbl, _, _, _ in ALERT_TEST_LABELS], name="เลือกเสียงเตือนที่จะทดสอบ"
        )
        self.alert_test_choice.SetSelection(1)
        self.test_alert_btn = wx.Button(page, label="ทดสอบเสียงเตือนและสีการ์ด")
        self.test_alert_btn.Bind(wx.EVT_BUTTON, self.on_test_alert)
        alert_row.Add(self.alert_test_choice, 1, wx.RIGHT, 8)
        alert_row.Add(self.test_alert_btn, 0)
        add_row(grid, wx.StaticText(page, label="ทดสอบเสียงเตือน (&Y):"), alert_row)

        info = wx.StaticText(page, label=self.diagnostic_info())
        box.Add(info, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        box.Add(wx.StaticText(page, label="บันทึกการทำงาน (&L):"), 0, wx.LEFT | wx.RIGHT, 12)
        self.log_text = wx.TextCtrl(
            page, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2, name="บันทึกการทำงาน"
        )
        box.Add(self.log_text, 1, wx.EXPAND | wx.ALL, 12)
        log_btns = wx.BoxSizer(wx.HORIZONTAL)
        copy_btn = wx.Button(page, label="คัดลอก log ทั้งหมด")
        clear_btn = wx.Button(page, label="ล้าง log")
        copy_btn.Bind(wx.EVT_BUTTON, self.on_copy_log)
        clear_btn.Bind(wx.EVT_BUTTON, lambda e: self.log_text.Clear())
        log_btns.Add(copy_btn, 0, wx.RIGHT, 8)
        log_btns.Add(clear_btn, 0)
        box.Add(log_btns, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        # ---- ปุ่มปิด ----
        close_btn = wx.Button(dlg, wx.ID_CANCEL, "ปิด (Esc)")
        close_btn.Bind(wx.EVT_BUTTON, lambda e: dlg.Hide())
        dlg_sizer = wx.BoxSizer(wx.VERTICAL)
        dlg_sizer.Add(nb, 1, wx.EXPAND | wx.ALL, 8)
        dlg_sizer.Add(close_btn, 0, wx.ALIGN_RIGHT | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        dlg.SetSizer(dlg_sizer)
        dlg.Bind(wx.EVT_CLOSE, self.on_settings_close)
        dlg.Bind(wx.EVT_CHAR_HOOK, self.on_settings_key)
        dlg.CentreOnParent()

    def diagnostic_info(self):
        ver = getattr(edge_tts, "__version__", "ไม่ทราบ")
        path = self.settings_path() or "(ไม่พบโฟลเดอร์ข้อมูลผู้ใช้)"
        local = (
            "SAPI5: พร้อมใช้งาน" if SAPI_AVAILABLE
            else "say (macOS): พร้อมใช้งาน" if SAY_AVAILABLE
            else "เสียงในเครื่อง: ไม่รองรับบนระบบนี้"
        )
        return (
            f"โปรแกรมเวอร์ชัน {APP_VERSION} · edge-tts {ver} · {local}\n"
            f"ไฟล์ตั้งค่า: {path}"
        )

    def refresh_alert_status(self):
        lines = []
        for key in ALERT_KEYS:
            path = find_alert_sound(key)
            lines.append(f"{key}: {'พบ — ' + path if path else 'ไม่พบไฟล์ (จะไม่เล่นเสียงนี้)'}")
        self.alert_status.SetLabel(
            "ไฟล์เสียงเตือน (วางในโฟลเดอร์ sounds):\n" + "\n".join(lines)
        )
        self.alert_status.GetParent().Layout()

    def on_open_settings(self, event=None):
        self.refresh_alert_status()
        self.settings_dlg.Show()
        self.settings_dlg.Raise()
        self.notebook.SetFocus()

    def on_settings_close(self, event):
        if self._closing:
            event.Skip()
        else:
            self.settings_dlg.Hide()

    def on_settings_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.settings_dlg.Hide()
        else:
            event.Skip()

    def on_font_slider(self, event):
        self.display.set_size(self.font_slider.GetValue())
        self.save_settings()

    def on_font_delta(self, delta):
        self.display.change_size(delta)
        self.font_slider.SetValue(self.display.msg_size)
        self.save_settings()

    def on_topmost(self, event):
        self.apply_topmost(self.topmost_chk.GetValue())
        self.save_settings()

    def on_copy_log(self, event):
        if wx.TheClipboard.Open():
            try:
                wx.TheClipboard.SetData(wx.TextDataObject(self.log_text.GetValue()))
            finally:
                wx.TheClipboard.Close()
            self.log("คัดลอก log ลงคลิปบอร์ดแล้ว")

    def on_test_alert(self, event):
        idx = self.alert_test_choice.GetSelection()
        if idx == wx.NOT_FOUND:
            idx = 1
        _, key, tag, speech = ALERT_TEST_LABELS[idx]
        self.log(f"กำลังทดสอบเสียงเตือน: {key}")
        item = make_item(key, "ผู้ทดสอบ", "ข้อความตัวอย่างสำหรับทดสอบ", tag, speech, is_test=True)
        self.speech_queue.put(item)

    # ------------------------------------------------------------------
    # แม่แบบข้อความที่จะอ่าน
    # ------------------------------------------------------------------
    def current_template_kind(self):
        idx = self.tpl_kind_choice.GetSelection()
        if 0 <= idx < len(TEMPLATE_KINDS):
            return TEMPLATE_KINDS[idx][0]
        return "normal"

    def load_template_into_ui(self):
        kind = self.current_template_kind()
        self._tpl_updating = True
        try:
            self.tpl_text.SetValue(self.templates.get(kind, TEMPLATE_DEFAULTS[kind]))
        finally:
            self._tpl_updating = False
        self.update_template_preview()

    def template_preview_text(self):
        kind = self.current_template_kind()
        no_msg = self.tpl_nomsg_chk.GetValue()
        return render_template(
            self.tpl_text.GetValue(), sample_values(kind, with_message=not no_msg)
        )

    def update_template_preview(self):
        self.tpl_preview.SetValue(self.template_preview_text() or TEMPLATE_EMPTY_NOTE)

    def on_tpl_kind_changed(self, event):
        self.load_template_into_ui()

    def on_tpl_text_changed(self, event):
        if self._tpl_updating:
            return
        self.templates[self.current_template_kind()] = self.tpl_text.GetValue()
        self.update_template_preview()
        self.refresh_cfg()

    def on_tpl_reset(self, event):
        kind = self.current_template_kind()
        self.templates[kind] = TEMPLATE_DEFAULTS[kind]
        self.load_template_into_ui()
        self.refresh_cfg()
        self.tpl_text.SetFocus()

    def on_tpl_test(self, event):
        kind = self.current_template_kind()
        speech = self.template_preview_text()
        sample = TEMPLATE_SAMPLES[kind]
        shown = "😊😊" if self.tpl_nomsg_chk.GetValue() else sample["message"]
        self.log(f"กำลังทดสอบอ่านรูปแบบ ({kind}): {speech or TEMPLATE_EMPTY_NOTE}")
        item = make_item(kind, SAMPLE_AUTHOR, shown, sample["tag"], speech, is_test=True)
        self.speech_queue.put(item)

    def set_conn(self, text):
        wx.CallAfter(self.display.set_conn, text)

    def setup_accelerators(self):
        names = ("start", "stop", "skip", "settings", "bigger", "smaller")
        ids = {k: wx.NewIdRef() for k in names}
        self.Bind(wx.EVT_MENU, self.on_start, id=ids["start"])
        self.Bind(wx.EVT_MENU, self.on_stop, id=ids["stop"])
        self.Bind(wx.EVT_MENU, self.on_skip, id=ids["skip"])
        self.Bind(wx.EVT_MENU, self.on_open_settings, id=ids["settings"])
        self.Bind(wx.EVT_MENU, lambda e: self.on_font_delta(+6), id=ids["bigger"])
        self.Bind(wx.EVT_MENU, lambda e: self.on_font_delta(-6), id=ids["smaller"])
        # Windows: Alt+ตัวอักษร ; macOS: ⇧⌘+ตัวอักษร (ACCEL_CTRL บน Mac คือปุ่ม Cmd)
        act = (wx.ACCEL_CTRL | wx.ACCEL_SHIFT) if IS_MAC else wx.ACCEL_ALT
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (act, ord("S"), ids["start"]),
            (act, ord("X"), ids["stop"]),
            (act, ord("K"), ids["skip"]),
            (act, ord("G"), ids["settings"]),
            (wx.ACCEL_CTRL, ord("="), ids["bigger"]),
            (wx.ACCEL_CTRL, wx.WXK_NUMPAD_ADD, ids["bigger"]),
            (wx.ACCEL_CTRL, ord("-"), ids["smaller"]),
            (wx.ACCEL_CTRL, wx.WXK_NUMPAD_SUBTRACT, ids["smaller"]),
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
            "alerts": self.alerts_chk.GetValue(),
            "device": (
                self.device_choice.GetStringSelection()
                if self.device_choice.GetSelection() > 0
                else ""
            ),
            "speed": self.speed_slider.GetValue(),
            "volume": self.volume_slider.GetValue(),
            "templates": dict(self.templates),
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
        elif engine == "say":
            voices = self.say_voices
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

        # macOS: เสียงของคำสั่ง say (ออฟไลน์)
        if SAY_AVAILABLE:
            voices = list_say_voices()
            self.say_voices = [name for name, _ in voices]
            self.say_thai = [name for name, loc in voices if loc.lower().startswith("th")]
            self.log(
                f"พบเสียง say บน macOS {len(voices)} เสียง (เสียงไทย {len(self.say_thai)} เสียง)"
            )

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
        self.display.set_conn("กำลังเชื่อมต่อแชท...")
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

        note = self._stop_note or "หยุดแล้ว"
        self._stop_note = None
        wx.CallAfter(self._reset_ui_stopped)
        self.set_conn(note)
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
                self.set_conn("เชื่อมต่อแชทแล้ว")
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
                self._stop_note = "การเชื่อมต่อแชทถูกตัด"
                break

            except fatal as e:
                self.log(f"ไลฟ์สดจบลงแล้ว ยังไม่เริ่ม หรือรหัสวิดีโอไม่ถูกต้อง ({type(e).__name__})")
                self._stop_note = "ไลฟ์จบแล้ว ยังไม่เริ่ม หรือรหัสวิดีโอไม่ถูกต้อง"
                break
            except Exception as e:
                if not self.is_running:
                    break
                attempt += 1
                if attempt > len(RECONNECT_DELAYS):
                    self.log(f"เชื่อมต่อแชทไม่สำเร็จหลังลองหลายครั้ง: {type(e).__name__}: {e}")
                    self._stop_note = "เชื่อมต่อแชทไม่สำเร็จ"
                    break
                delay = RECONNECT_DELAYS[attempt - 1]
                self.set_conn(f"แชทหลุด กำลังลองเชื่อมต่อใหม่ ({attempt}/{len(RECONNECT_DELAYS)})")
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
        cfg = self.cfg
        types = cfg.get("types", {})
        templates = cfg.get("templates", TEMPLATE_DEFAULTS)
        msg_type = c.type
        author_raw = str(c.author.name or "")
        msg_raw = str(c.message or "")
        amount = getattr(c, "amountString", "") or ""

        # ค่าที่ใช้ "อ่านออกเสียง": ตัดอีโมจิ/รหัสอีโมจิ/สัญลักษณ์ออก (หน้าจอยังแสดงข้อความเดิมครบ)
        author = speakable_text(author_raw) or "ผู้ชม"
        msg = speakable_text(msg_raw)

        badges = []
        if getattr(c.author, "isChatOwner", False):
            badges.append("เจ้าของช่อง")
        if getattr(c.author, "isChatModerator", False):
            badges.append("มอดเดอเรเตอร์")
        if getattr(c.author, "isChatSponsor", False):
            badges.append("สมาชิก")

        kind = None
        tag = ""
        if msg_type == "textMessage" and types.get("normal"):
            if msg_raw.strip():
                kind = "normal"
        elif msg_type == "superChat" and types.get("superchat"):
            kind, tag = "superchat", f"Super Chat {amount}".strip()
        elif msg_type == "superSticker" and types.get("sticker"):
            kind, tag = "supersticker", f"Super Sticker {amount}".strip()
        elif msg_type == "newSponsor" and types.get("member"):
            kind, tag = "membership", "สมาชิกใหม่"

        if kind is None:
            return

        template = templates.get(kind)
        if not isinstance(template, str):
            template = TEMPLATE_DEFAULTS[kind]
        values = {
            "author": author,
            "message": msg,
            "amount": clean_text_for_tts(amount),
            "role": " ".join(badges),
        }
        speech = render_template(template, values)  # ว่าง = แสดงบนหน้าจออย่างเดียว
        if kind == "normal" and not msg:
            speech = ""  # แชทปกติที่ไม่มีอะไรให้อ่าน (เช่น อีโมจิล้วน) แสดงอย่างเดียว ไม่อ่านชื่อลอย ๆ

        tag = " · ".join([t for t in [tag] + badges if t])
        self.log(f"[{msg_type}] {speech or '(แสดงอย่างเดียว ไม่อ่านออกเสียง)'}")
        item = make_item(kind, author_raw, msg_raw, tag, speech)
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

    def _pick_say_voice(self, cfg, primary):
        voices = self.say_voices
        if primary and cfg["random"] and voices:
            return random.choice(self.say_thai or voices)
        if cfg["engine"] == "say" and cfg["voice"] in voices:
            return cfg["voice"]
        return ""  # ใช้เสียงเริ่มต้นของ macOS

    def prepare(self, item):
        """สร้างเสียงของข้อความ คืน dict ที่ play_worker เล่นต่อได้ (หรือ kind='none' ถ้าไม่มีเสียง)"""
        cfg = self.cfg
        text = item["speech"]
        is_test = item["is_test"]
        base = {"item": item, "kind": "none", "path": None, "label": "", "cfg": cfg}

        if not text:  # แม่แบบว่าง: แสดงอย่างเดียว (เสียงเตือนยังเล่นตามปกติ)
            return base
        if not re.search(r"\w", text):
            self.log("ข้ามข้อความที่ไม่มีตัวอักษรให้อ่าน")
            return base

        primary = cfg["engine"]
        order = [primary]
        if cfg["fallback"]:
            order += [e for e in ("edge", "gtts", "sapi", "say") if e != primary]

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
            elif engine == "say" and SAY_AVAILABLE:
                voice = self._pick_say_voice(cfg, is_primary)
                base.update(kind="say", voice=voice, label=f"say ({voice or 'ค่าเริ่มต้น'})")
                return base

        self.log("ไม่สามารถสร้างเสียงได้จากทุก Engine")
        wx.CallAfter(self.display.set_warning, "⚠ สร้างเสียงไม่ได้ (ดูแท็บวินิจฉัยในตั้งค่า)")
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
            if prep["kind"] != "none":
                wx.CallAfter(self.display.set_warning, "")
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

    def _play_say(self, prep, is_test):
        """เล่นด้วยคำสั่ง say ของ macOS (ปรับความเร็วได้ ส่วนความดังและอุปกรณ์ใช้ตามระบบ)"""
        if not self._say_noted:
            self._say_noted = True
            self.log("หมายเหตุ: เสียง say ใช้ความดังและอุปกรณ์เสียงออกตามที่ตั้งไว้ในระบบ macOS")
        cmd = ["say"]
        if prep.get("voice"):
            cmd += ["-v", prep["voice"]]
        wpm = max(60, int(round(175 * prep["cfg"]["speed"] / 100)))
        cmd += ["-r", str(wpm), "--", prep["item"]["speech"]]
        try:
            proc = subprocess.Popen(cmd)
        except Exception as e:
            self.log(f"เรียกคำสั่ง say ไม่สำเร็จ: {e}")
            return
        try:
            while proc.poll() is None:
                if not self._should_continue(is_test):
                    proc.terminate()
                    break
                time.sleep(0.05)
        finally:
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()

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
            elif prep["kind"] == "say":
                if is_test:
                    self.log(f"กำลังเล่นเสียงทดสอบผ่าน: {prep['label']}")
                self._play_say(prep, is_test)
        finally:
            self._discard_prepared(prep)
            wx.CallAfter(self.display.set_finished)

    def notify_attention(self, item):
        """กะพริบแถบงานเมื่อมี Super Chat / สมาชิกใหม่ ระหว่างที่หน้าต่างไม่ได้อยู่ด้านหน้า"""
        if not item["alert"] or not self.flash_chk.GetValue():
            return
        try:
            if self.IsIconized() or not self.IsActive():
                self.RequestUserAttention()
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
        self._closing = True
        self.save_settings()
        try:
            self.display.timer.Stop()
        except Exception:
            pass
        try:
            pygame.mixer.music.stop()
            pygame.mixer.quit()
        except Exception:
            pass
        try:
            self.settings_dlg.Destroy()
        except Exception:
            pass
        self.Destroy()


if __name__ == "__main__":
    app = wx.App(False)
    app.SetAppName("yt_tts")
    frame = YouTubeTTSFrame()
    frame.Show()
    app.MainLoop()
