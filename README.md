# YouTube Live TTS Reader

โปรแกรมเดสก์ท็อปที่ **อ่านแชทสดของ YouTube ออกเสียง** และแสดงข้อความตัวใหญ่ให้เห็นชัด ๆ
เหมาะกับคนที่ไลฟ์แล้วอยากรู้สถานะแชท โดยไม่ต้องจ้องหน้าจอตลอดเวลา

- **ไม่ต้องใช้ YouTube API** ไม่ต้องสมัครคีย์ ไม่มีโควตา
- **เสียงอ่านฟรี** Edge TTS, Google TTS และเสียงในเครื่อง (SAPI5 บน Windows / `say` บน macOS)
- **เป็นโปรแกรมเดี่ยว** ดาวน์โหลดไฟล์เดียว ไม่ต้องติดตั้ง Python

## ดาวน์โหลด

> รุ่นล่าสุดอยู่ที่หน้า [Releases](https://github.com/NVDATH/yt-tts/releases/latest)

[![Download for Windows](https://img.shields.io/badge/Download-Windows_x64-0078D6?style=for-the-badge)](https://github.com/NVDATH/yt-tts/releases/latest/download/yt_tts-windows-x64.exe)
[![Download for Mac Apple Silicon](https://img.shields.io/badge/Download-Mac_Apple_Silicon-000000?style=for-the-badge)](https://github.com/NVDATH/yt-tts/releases/latest/download/yt_tts-macos-apple-silicon.zip)
[![Download for Mac Intel](https://img.shields.io/badge/Download-Mac_Intel-555555?style=for-the-badge)](https://github.com/NVDATH/yt-tts/releases/latest/download/yt_tts-macos-intel.zip)

| เครื่องของคุณ | ไฟล์ |
|---|---|
| Windows 10/11 (64 บิต) | `yt_tts-windows-x64.exe` |
| Mac ชิป Apple (M1 / M2 / M3 / M4) | `yt_tts-macos-apple-silicon.zip` |
| Mac ชิป Intel | `yt_tts-macos-intel.zip` |

ไม่แน่ใจว่าเป็น Mac ชิปไหน: เมนู Apple → **เกี่ยวกับ Mac เครื่องนี้** ถ้าเห็นคำว่า "Chip: Apple M…" คือ Apple Silicon ถ้าเห็น "Processor: Intel…" คือ Intel

> **สถานะ:** Windows ทดสอบใช้งานจริงแล้ว **macOS ยังเป็นรุ่นทดลอง** ยังไม่เคยทดสอบบนเครื่อง Mac จริง ถ้าเจอปัญหาช่วยแจ้งด้วย

## วิธีเปิดครั้งแรก

โปรแกรมยังไม่ได้เซ็นชื่อกับ Microsoft/Apple ระบบจึงเตือนก่อนเปิด ซึ่งเป็นเรื่องปกติของโปรแกรมที่ไม่ได้ซื้อใบรับรอง

**Windows**
1. ดับเบิลคลิก `yt_tts-windows-x64.exe`
2. ถ้าขึ้นหน้าต่าง "Windows protected your PC" ให้กด **More info** (ข้อมูลเพิ่มเติม) แล้วกด **Run anyway** (เรียกใช้งานต่อไป)

**macOS**
1. ดับเบิลคลิกไฟล์ `.zip` เพื่อแตกไฟล์ แล้วลาก `yt_tts.app` ไปไว้ในโฟลเดอร์ **Applications**
2. ลองเปิดโปรแกรม ถ้าถูกบล็อก ให้ไปที่ **การตั้งค่าระบบ → ความเป็นส่วนตัวและความปลอดภัย** แล้วกด **Open Anyway** (เปิดต่อไป) ที่ท้ายหน้า
3. ถ้ายังไม่ได้ ให้เปิด Terminal แล้วรันคำสั่งนี้ จากนั้นเปิดโปรแกรมใหม่
   ```
   xattr -dr com.apple.quarantine /Applications/yt_tts.app
   ```

## วิธีใช้งาน

1. เปิดโปรแกรม วางลิงก์ไลฟ์สด (หรือ Video ID 11 หลัก) ในช่องด้านบน
2. กด **เริ่มอ่านแชท**
3. ข้อความที่อ่านจะขึ้นเป็นการ์ดตัวใหญ่ที่หน้าหลัก ย่อโปรแกรมไว้เบื้องหลังได้ พอได้ยินเสียงเตือนค่อยแว่บมาดู
   ถ้ามี Super Chat หรือสมาชิกใหม่ขณะหน้าต่างอยู่เบื้องหลัง แถบงานจะกะพริบ
4. ปรับเสียง ความเร็ว อุปกรณ์เสียง และหมวดข้อความที่จะอ่านได้ที่ปุ่ม **ตั้งค่า...**

สีของการ์ด: เทาเข้ม = แชทปกติ · เหลือง = Super Chat · ฟ้า = Super Sticker · เขียว = สมาชิกใหม่

### ตั้งค่า (แยกเป็นแท็บ)

| แท็บ | ทำอะไรได้ |
|---|---|
| เสียงอ่าน | เลือกเอนจิน เสียงหลัก ความเร็ว ความดัง สุ่มเสียง และเสียงสำรองอัตโนมัติ |
| เสียงเตือนและอุปกรณ์ | เลือกอุปกรณ์เสียงออก เปิด/ปิดเสียงเตือน ดูว่าพบไฟล์เสียงเตือนหรือไม่ |
| ข้อความที่จะอ่าน | เลือกหมวด: แชทปกติ / Super Chat / Super Sticker / สมาชิกใหม่ (ค่าเริ่มต้นไม่อ่านแชทปกติ) |
| การแสดงผล | ขนาดตัวอักษร อยู่บนสุดเสมอ กะพริบแถบงาน |
| วินิจฉัย | ทดสอบเสียงอ่านและเสียงเตือน ดู log คัดลอก log เพื่อส่งให้ผู้พัฒนา |

### คีย์ลัด

| การทำงาน | Windows | macOS |
|---|---|---|
| เริ่มอ่านแชท | Alt+S | ⇧⌘S |
| หยุด | Alt+X | ⇧⌘X |
| ข้ามข้อความที่กำลังอ่าน | Alt+K | ⇧⌘K |
| เปิดตั้งค่า | Alt+G | ⇧⌘G |
| ตัวอักษรใหญ่ขึ้น / เล็กลง | Ctrl++ / Ctrl+- | ⌘+ / ⌘- |

หน้าต่างตั้งค่าปิดได้ด้วย Esc

## เสียงอ่าน

| เอนจิน | ต้องใช้เน็ต | หมายเหตุ |
|---|---|---|
| Edge TTS | ใช่ | เสียงธรรมชาติ มีเสียงสุ่มได้ ใช้บริการที่ไม่เป็นทางการของ Microsoft เสียงบางตัวอาจใช้ไม่ได้เป็นช่วง ๆ (ช่วงนี้ `th-TH-PremwadeeNeural` ไม่ส่งเสียงกลับ จึงใช้ Niwat เป็นค่าเริ่มต้น และโปรแกรมจะพักเสียงที่ล้มไว้ 10 นาทีโดยอัตโนมัติ) |
| Google TTS (gTTS) | ใช่ | เสถียร มีเสียงไทยเสียงเดียว ปรับความเร็วได้แค่ปกติ/ช้า |
| SAPI5 (Windows) | ไม่ | เสียงที่ติดตั้งในเครื่อง มีตัวกรองรายการเสียง |
| `say` (macOS) | ไม่ | เสียงของระบบ ถ้ามีเสียงไทยจะอยู่ต้นรายการ ปรับความเร็วได้ ความดังและอุปกรณ์เสียงใช้ตามระบบ |

ถ้าเสียงหลักขัดข้อง และเปิด "ใช้เสียงสำรองอัตโนมัติ" ไว้ (เปิดเป็นค่าเริ่มต้น) โปรแกรมจะลองเอนจินอื่นให้เอง

## เสียงเตือนแบบกำหนดเอง

ตั้งชื่อไฟล์เสียงเป็น `membership`, `superchat`, `supersticker` (นามสกุล `.wav` `.mp3` `.ogg` หรือ `.flac`)
แล้ววางในโฟลเดอร์ `sounds` โปรแกรมจะหาตามลำดับนี้

1. `sounds` ในโฟลเดอร์ข้อมูลผู้ใช้ (ด้านล่าง) ใช้ทับของเดิมได้โดยไม่ต้องดาวน์โหลดรุ่นใหม่
2. `sounds` ข้างไฟล์โปรแกรม
3. ไฟล์ที่ฝังมากับโปรแกรม

ดูว่าพบไฟล์ไหนบ้างได้ที่ ตั้งค่า → เสียงเตือนและอุปกรณ์ หรือทดสอบที่ ตั้งค่า → วินิจฉัย

## ไฟล์ตั้งค่า

| ระบบ | ที่เก็บ |
|---|---|
| Windows | `%APPDATA%\yt_tts\settings.json` |
| macOS | `~/Library/Application Support/yt_tts/settings.json` |

ลบไฟล์นี้เพื่อรีเซ็ตทุกอย่างกลับเป็นค่าเริ่มต้น

## แก้ปัญหาเบื้องต้น

| อาการ | ลองทำ |
|---|---|
| Edge TTS ไม่มีเสียง / log ขึ้น "No audio was received" | เลือกเสียงอื่น หรือเปลี่ยนไปใช้ gTTS / เสียงในเครื่อง หรือเปิดเสียงสำรองอัตโนมัติไว้ |
| ไม่ได้ยินเสียงเลย | ตั้งค่า → เสียงเตือนและอุปกรณ์ → เปลี่ยนอุปกรณ์เสียงออก แล้วกดทดสอบเสียงในแท็บวินิจฉัย |
| แชทหยุดเดิน | ดูแถบสถานะ ถ้าขึ้น "ลองเชื่อมต่อใหม่" ให้รอสักครู่ ถ้าไลฟ์จบหรือรหัสวิดีโอผิดโปรแกรมจะหยุดเอง |
| อยากส่งปัญหาให้ผู้พัฒนา | ตั้งค่า → วินิจฉัย → คัดลอก log ทั้งหมด แล้ววางส่งมา |

## ข้อควรรู้

- โปรแกรมนี้ **ไม่เป็นทางการ** และไม่เกี่ยวข้องกับ YouTube, Google, Microsoft หรือ Apple
  ใช้ [pytchat](https://github.com/taizan-hokuto/pytchat) อ่านแชทสาธารณะ และใช้บริการเสียงผ่าน [edge-tts](https://github.com/rany2/edge-tts) และ [gTTS](https://github.com/pndurette/gTTS)
- ช่องทางเหล่านี้ไม่มีสัญญาบริการรองรับ อาจใช้ไม่ได้ชั่วคราวหรือถาวรเมื่อผู้ให้บริการเปลี่ยนระบบ
- สร้างขึ้นเพื่อใช้ส่วนตัวหรือในกลุ่มเล็ก ไม่ได้ออกแบบมาสำหรับแจกจ่ายเป็นวงกว้าง

## สำหรับนักพัฒนา

**รันจากซอร์สโค้ด** (Python 3.11)

```
pip install -r requirements.txt
python yt_tts.py
```

**Build เอง**

```
# Windows
pyinstaller --noconsole --onefile --collect-all certifi --hidden-import pygame._sdl2.audio --add-data "sounds;sounds" --name yt_tts yt_tts.py

# macOS
pyinstaller --windowed --collect-all certifi --hidden-import pygame._sdl2.audio --add-data "sounds:sounds" --name yt_tts yt_tts.py
```

**ออก release ใหม่**

1. แก้ `APP_VERSION` ใน `yt_tts.py` และเพิ่มหัวข้อ `## [เลขเวอร์ชัน] - วันที่` ใน `CHANGELOG.md`
2. commit และ push แล้วสร้าง tag
   ```
   git tag v0.1.0
   git push origin v0.1.0
   ```
3. GitHub Actions จะ build ทั้ง 3 แพลตฟอร์มและสร้าง Release ให้เอง (เลขใน tag ต้องตรงกับ `APP_VERSION` ไม่เช่นนั้น workflow จะหยุด)

ไฟล์สำคัญ: `yt_tts.py` (โปรแกรมทั้งหมด) · `requirements.txt` · `sounds/` · `CHANGELOG.md` · `.github/workflows/build.yml`

ดูประวัติการเปลี่ยนแปลงใน [CHANGELOG.md](CHANGELOG.md)
