# 🐉 D&D AI Dungeon Master Bot (Discord + Google Gemini)

บอท Discord ที่ทำหน้าที่เป็น **AI Dungeon Master (DM)** สำหรับเล่น D&D / TTRPG กับเพื่อนในเซิร์ฟเวอร์ส่วนตัว  
ขับเคลื่อนด้วย **Google Gemini API (`google-genai`)** + **ระบบทอยเต๋าและเก็บสถานะจริงด้วยโค้ด (SQLite)** เพื่อให้ AI เล่าเรื่องได้สนุกโดยไม่มั่วค่า HP เงิน หรือผลลูกเต๋า

---

## 🧩 การแบ่งหน้าที่ในโปรเจกต์ (Team Ownership)

| บทบาท | รับผิดชอบส่วนไหน | ไฟล์ที่เกี่ยวข้อง |
|---|---|---|
| **คุณ (Game Designer & Story)** | ออกแบบโลก, เนื้อเรื่อง, เควสต์, NPC, มอนสเตอร์, ไอเทม และสไตล์การเล่าของ DM | โฟลเดอร์ [`content/`](content/) ทั้งหมด (แก้แล้วใช้ `/dm_reload` ได้ทันที) |
| **ส่วนแกนหลักที่สร้างไว้ให้แล้ว (Core Bot)** | โครงสร้างบอท Discord, เชื่อมต่อ Gemini Function Calling, ระบบทอยเต๋า, SQLite, สรุปความจำอัตโนมัติ และชุดเทสต์ | `src/dnd_dm_bot/`, `tests/` |
| **เพื่อนของคุณ (Dev Partner)** | ดูรายการงานต่อยอดด้านล่าง เช่น ระบบต่อสู้ Initiative, อัปเกรด Character Sheet, แผนที่/ภาพประกอบ, และนำบอทขึ้นโฮสต์ 24 ชม. | ดูหัวข้อ **งานแนะนำสำหรับเพื่อน** ด้านล่าง |

---

## 📋 งานแนะนำสำหรับเพื่อน (Next Milestones / Issues)

ส่วนที่แยกให้เพื่อนหยิบไปต่อยอดได้ทันทีโดยไม่ชนกับไฟล์เนื้อเรื่องใน `content/`:

1. **ระบบต่อสู้แบบ Turn-based (`combat.py`)**
   - เพิ่มคำสั่ง `/combat_start`, `/initiative`, `/next_turn`, `/combat_end` เก็บลำดับเทิร์นและ HP มอนสเตอร์ใน SQLite
2. **อัปเกรด Character Sheet & เลเวลอัป**
   - เพิ่มคำสั่ง `/char_edit`, `/char_stats` (ปรับ STR/DEX/CON/INT/WIS/CHA พร้อมคำนวณ Modifier อัตโนมัติ), และระบบ XP / Level Up
3. **Interactive UI ของ Discord (Buttons / Modals)**
   - ทำ Modal ฟอร์มสร้างตัวละครสวยๆ และปุ่มกดทอยเต๋า / กดเลือกตัวเลือกท้ายข้อความ DM
4. **ระบบบันทึกภาพประกอบฉาก / แผนที่ (Optional)**
   - เพิ่มคำสั่งสร้างหรือแนบภาพแผนที่/NPC จากโฟลเดอร์ `assets/` เวลาเปลี่ยนฉาก
5. **Deployment / Hosting**
   - เขียน `Dockerfile` หรือตั้งค่าขึ้น Railway / Render / VPS เพื่อให้บอทออนไลน์ 24 ชั่วโมง

---

## 🚀 วิธีติดตั้งและรันบอทในเครื่อง (Windows)

### 1. สร้างบอทใน Discord Developer Portal
1. ไปที่ [Discord Developer Portal](https://discord.com/developers/applications) → กด **New Application**
2. เข้าเมนู **Bot** → กด **Reset Token** แล้วคัดลอก Token เก็บไว้
3. ในหน้า **Bot** เดียวกัน เลื่อนลงมาเปิด **Message Content Intent** (สำคัญมาก ถ้าต้องการให้บอทอ่านแชทโหมด Auto-DM)
4. เข้าเมนู **OAuth2 → URL Generator**:
   - Scopes: ติ๊ก `bot` และ `applications.commands`
   - Bot Permissions: ติ๊ก `Send Messages`, `Embed Links`, `Read Message History`, `View Channels`
   - นำ URL ที่ได้ไปเปิดในเบราว์เซอร์เพื่อเชิญบอทเข้าเซิร์ฟเวอร์ของคุณ

### 2. ขอ Gemini API Key
1. ไปที่ [Google AI Studio](https://aistudio.google.com/apikey) → สร้าง API Key

### 3. ตั้งค่าไฟล์ `.env` และรันบอท
1. คัดลอก `.env.example` เป็น `.env`
2. ใส่ `DISCORD_TOKEN` และ `GEMINI_API_KEY` ลงใน `.env` (แนะนำให้ใส่ `DISCORD_GUILD_ID` ด้วยเพื่อให้ Slash Command ขึ้นทันที)
3. รันบอทได้เลยผ่าน `run.bat` หรือใน PowerShell:
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONPATH="src"
.\.venv\Scripts\python.exe -m dnd_dm_bot
```

---

## 🎮 คำสั่งทั้งหมดใน Discord

| คำสั่ง | หน้าที่ |
|---|---|
| `/char_create` | สร้างหรือแก้ไขตัวละครของคุณในห้องนี้ |
| `/char_sheet` | ดูการ์ดตัวละคร HP, AC, ทอง และกระเป๋าไอเทม |
| `/party` | ดูสมาชิกปาร์ตี้และสถานการณ์ปัจจุบันของห้อง |
| `/dm_start` | เริ่มแคมเปญใหม่จากไฟล์ใน `content/` (DM จะเปิดฉากให้ทันที) |
| `/dm_action` | ส่งการกระทำหรือคำพูดของตัวละครให้ AI DM |
| `/dm_mode` | เปิด/ปิดโหมด **Auto-DM** (พิมพ์แชทเล่น RP ได้เลย; พิมพ์ `//` นำหน้าหากคุยกันนอกเกม) |
| `/dm_reload` | โหลดไฟล์เนื้อเรื่อง/เกมดีไซน์จาก `content/` ใหม่ทันทีโดยไม่ต้องรีสตาร์ทบอท |
| `/dm_summary` | สรุปเนื้อเรื่องที่ผ่านมาและบันทึกความจำของ DM |
| `/roll` | ทอยลูกเต๋า เช่น `1d20+5`, `2d20kh1` (Advantage), `2d20kl1` (Disadvantage), `4d6dl1` |

---

## 🧪 รันชุดทดสอบ (Tests)

```powershell
.\.venv\Scripts\pytest.exe -v
```
