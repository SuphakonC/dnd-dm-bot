# 🐉 D&D AI Dungeon Master Bot — สุริยันดับใต้หุบผาคริสตัล (The Shattered Sun of Aethel-Varn)

บอท Discord ที่ทำหน้าที่เป็น **AI Dungeon Master (DM)** สำหรับแคมเปญ **สุริยันดับใต้หุบผาคริสตัล (Level 1 -> Level 5)**  
ขับเคลื่อนด้วย **Google Gemini API (`google-genai`)** + **ระบบทอยเต๋าและติดตามกลไกเฉพาะแคมเปญด้วยโค้ดจริง (SQLite)**

---

## ✨ ระบบเฉพาะแคมเปญที่บอทรองรับอัตโนมัติ

- **🌑 นาฬิกาจันทรคราส (Eclipse Clock: 0–10):** ติดตามระดับความวิกฤตของหุบเขา (`รุ่งสางสลัว` → `อัสดงคืบคลาน` → `รัตติกาลอำมหิต` → `มหาสุริยคราส`) ผ่าน Tool `update_eclipse_clock`
- **🌫️ มลทินเถ้าถ่าน (Ash-Taint: 0–5 ต่อตัวละคร):** คำนวณค่า CON Save (`DC = 10 + T`) พร้อมแสดงผลดี (Gift of Ash) และผลเสีย (Curse of Ash) บน `/char_sheet`
- **🏮 ระบบตะเกียงอำพัน (Lantern Oil):** ติดตามชั่วโมงแสงสว่างคงเหลือและแจ้งเตือนเมื่อตะเกียงดับในเขตหมอก
- **⚖️ ความสัมพันธ์ 3 ขั้วอำนาจ (`-3` ถึง `+3`):** ภาคีผู้เฝ้าสุริยัน, สหภาพโคมไฟ, และกลุ่มผู้กระซิบในกระจก
- **🗺️ แผนที่ภาพความละเอียดสูงครบทั้ง 7 ใบ (`/map` + Web VTT):** แผนที่ภูมิภาค, เมืองหลวงนครากระจกเงา, และ Battlemap กริด 5 ฟุต + พิกัด `A–P / 1–12` ครบทั้ง 4 องก์ (Act I ซ่อน/เปิด R4, Act II เหมืองเหล็กเก่า, Act III ปริศนา Mirror-Beam, Act IV ยอดหอคอยศิลาขาว)
- **🌐 เว็บ Companion แบบ Interactive (`web/index.html`):** เปิดดูแผนที่ทั้ง 7 ใบพร้อมวาง/ลากหมากตัวละคร, คุม Eclipse Clock / ตะเกียง / 3 ฝ่าย / Ash-Taint, ทอยเต๋า และเปิดฉากบัง DM ได้ในเบราว์เซอร์ (รองรับ GitHub Pages!)
- **🎭 รองรับทั้ง 2 โหมดในบอทเดียว (Hybrid Human DM + AI DM):** คุณสามารถเป็น DM เล่าเรื่องเองในห้องเสียง (`human_dm:True` ใช้งานได้แม้ยังไม่ใส่ Gemini Key!) หรือให้ Gemini เป็น AI DM เต็มตัว หรือแอบปรึกษา AI หลังฉากบังด้วย `/dm_assist` ก็ได้
- **🔒 ส่วนตัวไม่รกห้อง:** `/char_sheet`, `/char_roster`, `/rules`, `/help`, `/dm_whisper`, `/dm_assist` แสดงแบบ **Ephemeral (เห็นเฉพาะคนกด)** เป็นค่าเริ่มต้น
- **🆙 ระบบเลเวลอัป & อัปสกิล (Level 1 → 5):** รองรับทั้ง XP และ Milestone ตามองก์ คำนวณ Hit Die HP, ปลดล็อกสกิลอาชีพทุกเลเวล, อัปค่าพลัง ASI (รวม CON ย้อนหลัง!) และฝึกทักษะใหม่ผ่าน `/char_levelup` และ `/char_upgrade`

---

## 🧩 การแบ่งหน้าที่ในโปรเจกต์ (Team Ownership)

| บทบาท | รับผิดชอบส่วนไหน | ไฟล์ที่เกี่ยวข้อง |
|---|---|---|
| **Game Designer & Story** | โลก, เนื้อเรื่อง 4 องก์, NPC, มอนสเตอร์, ไอเทม, แผนที่ และสไตล์ DM | [`content/`](content/), [`docs/campaign_bible.md`](docs/campaign_bible.md) |
| **Core Bot (พร้อมใช้งาน)** | Discord Bot, Gemini Function Calling, Dice Roller, SQLite (Eclipse/Taint/Lantern/Factions), `/map` และชุดเทสต์ | `src/dnd_dm_bot/`, `tests/` |
| **Dev Partner (`snibzyz`)** | ดูรายการงานต่อยอดด้านล่าง เช่น Combat Initiative, Character Sheet Stats, Discord UI Buttons/Modals และ Hosting | ดูหัวข้อ **งานแนะนำสำหรับเพื่อน** |

---

## 📋 งานแนะนำสำหรับเพื่อน (`snibzyz`)

1. **ระบบต่อสู้แบบ Turn-based (`combat.py`)**
   - เพิ่ม `/combat_start`, `/initiative`, `/next_turn`, `/combat_end` + ตัวติดตาม HP มอนสเตอร์ (รองรับ Lair Action Initiative 20 ของ Echo of Vael'Kor!)
2. **อัปเกรด Character Sheet & เลเวลอัป**
   - เพิ่ม `/char_edit`, `/char_stats` (STR/DEX/CON/INT/WIS/CHA + Modifier) และปรับ Max HP อัตโนมัติเมื่อโดน Ash-Taint ระดับ 2
3. **Interactive UI ของ Discord (Buttons / Modals)**
   - ฟอร์ม Modal สร้างตัวละคร และปุ่มกดทอยเต๋า / กดเลือกทางเลือกท้ายข้อความ DM
4. **Fog-of-War สำหรับแผนที่ดันเจี้ยน**
   - อัปเกรด `/map reliquary` ให้ค่อยๆ เปิดห้อง `[R4]` เมื่อปาร์ตี้ค้นพบประตูลับแล้ว
5. **Deployment / Hosting**
   - เขียน `Dockerfile` หรือตั้งค่าขึ้น Railway / Render / VPS เพื่อให้ออนไลน์ 24 ชั่วโมง

---

## 🚀 วิธีติดตั้งและรันบอทในเครื่อง (Windows)

### 1. สร้างบอทใน Discord Developer Portal
1. ไปที่ [Discord Developer Portal](https://discord.com/developers/applications) → **New Application** → เมนู **Bot** → **Reset Token**
2. เปิด **Message Content Intent** ในหน้า Bot
3. เข้า **OAuth2 → URL Generator** ติ๊ก `bot`, `applications.commands` และสิทธิ์ `Send Messages`, `Embed Links`, `Attach Files`, `Read Message History`, `View Channels` *(และติ๊ก `Manage Channels`, `Manage Roles`, `Manage Messages` เพื่อใช้คำสั่ง `/dm_setup_server` และ `/dm_role` จัดห้องอัตโนมัติ!)* แล้วเชิญเข้าเซิร์ฟเวอร์

### 2. ขอ Gemini API Key & ตั้งค่า `.env`
1. สร้างคีย์จาก [Google AI Studio](https://aistudio.google.com/apikey)
2. คัดลอก `.env.example` เป็น `.env` แล้วใส่ `DISCORD_TOKEN`, `GEMINI_API_KEY` (และ `DISCORD_GUILD_ID` เพื่อให้ Slash Command ซิงค์ทันที)
3. รันผ่าน `run.bat` หรือ:
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONPATH="src"
.\.venv\Scripts\python.exe -m dnd_dm_bot
```

---

## 🎮 คำสั่งทั้งหมดใน Discord

| คำสั่ง | หน้าที่ |
|---|---|
| `/char_roster` | เปิดหน้าต่างพรีวิวเทียบ Player Card ทั้ง 7 สายแบบ Interactive พร้อมปุ่ม **"✅ เลือกตัวละครนี้"** และกันเลือกซ้ำ |
| `/char_preset` | เลือกตัวละครเริ่มต้นแบบ Dynamic Autocomplete (ดึงสดจาก YAML + กันเพื่อนเลือกซ้ำ) |
| `/char_hooks` | ดูปมพื้นหลังตัวละคร Session 0 สำหรับผูกเรื่องกับ 3 ขั้วอำนาจ |
| `/char_create` | สร้างตัวละครเอง (ตั้งค่าพลัง HP, AC, Saving Throws, อาวุธเริ่มต้น และสกิลตามอาชีพอัตโนมัติ) |
| `/char_levelup` | เลเวลอัปตัวละคร (Level 1 → 5) แบบ XP หรือ Milestone + ปลดล็อกสกิลอาชีพ |
| `/char_upgrade` | ใช้แต้ม ASI อัปค่าพลัง (STR–CHA) หรือใช้แต้มฝึกทักษะใหม่ (Atomic Transaction) |
| `/char_sheet` | ดู Player Card ครบ 100% แบบ **เห็นเฉพาะตัวเอง** (เลือก `public:True` เพื่อโชว์เพื่อน) |
| `/rules` | ดูกติกาเฉพาะแคมเปญทั้ง 4 ระบบแบบเห็นเฉพาะตัวเอง |
| `/help` | ดูคู่มือคำสั่งทั้งหมดแยกตาม Player / Human DM / AI DM |
| `/time` | ดูวัน/เวลาและช่วงแสงในหุบเขา (DM/Admin เลื่อนเวลาได้พร้อมหักแสงตะเกียงในหมอกและนับ Downtime 7 วันอัตโนมัติ) |
| `/rest` | พักสั้น Short Rest (ใช้ Hit Die ฮีล) หรือพักยาว Long Rest (บังคับใช้กฎหมอกเถ้า & Eclipse Clock) |
| `/use_item` | ใช้ไอเทมสิ้นเปลืองในคลิกเดียว (น้ำมันตะเกียง +6 ชม., ยาหยาดสุริยัน -1 Taint, โพชั่นฮีล 2d4+2) |
| `/clues` | ดูบอร์ดเบาะแส หลักฐานที่ค้นพบ สถานะโลก และวัน/เวลาในเกม |
| `/party` | ดูสมาชิกปาร์ตี้, วัน/เวลา, Eclipse Clock, แสงตะเกียง และความสัมพันธ์ 3 ฝ่าย |
| `/map` | แสดงแผนที่ภาพครบทั้ง 7 ใบ (`regional`, `mirrorgate`, `reliquary`, `reliquary_r4`, `iron_mine`, `astral_vault`, `ivory_spire`) |
| `/dm_setup_server` | `[Admin]` สร้าง Role `DM`/`Player`, หมวด `Dungeon and Dragon`, ห้องทั้ง 5 ห้อง พร้อมโพสต์ปฐมบท+แผนที่ใน `#rules-and-lore` และโพยลับใน `#dm-screen` อัตโนมัติ |
| `/dm_cleanup_server` | `[Admin]` ลบห้องทั้งหมดใต้หมวด `Dungeon and Dragon` พร้อมล้างเซฟ SQLite ในคำสั่งเดียว (มีปุ่มยืนยันกันพลาด) |
| `/dm_campaign_room` | `[DM/Admin]` สร้างห้องแคมเปญใหม่ (`create`), เก็บเข้ากรุอ่านอย่างเดียว (`archive`), หรือลบห้องพร้อมล้างเซฟ (`delete`) |
| `/dm_role` | `[DM/Admin]` แจกหรือถอด Role `Player` / `DM` ให้เพื่อนในเซิร์ฟเวอร์ |
| `/dm_lore` | `[DM/Admin]` เปิดโพยลับหลังฉากบัง DM (ความลับ, NPC, ห้อง R1-R6, Stat บอส, Fail-Forward — เห็นคนเดียว) |
| `/dm_start` | `[DM/Admin]` เริ่มหรือรีเซ็ตแคมเปญ (เลือก `human_dm:True` เป็น DM เอง หรือ `False` ให้ AI เปิดฉาก + การ์ดกติกา) |
| `/dm_xp` | `[DM/Admin]` แจก XP ให้ทั้งปาร์ตี้ (`all`) หรือรายคนพร้อมแจ้งเตือนคนพร้อมเลเวลอัป |
| `/dm_clue` | `[DM/Admin]` จดเบาะแสลง `/clues` หรือตั้ง World Flag ของแคมเปญ |
| `/dm_mist` | `[DM/Admin]` สุ่มตารางเหตุการณ์ในหมอก `1d8` (เลือกซ่อนหลังฉากบัง DM ได้) |
| `/dm_assist` | `[DM/Admin]` แอบปรึกษา AI Co-DM หลังฉากบังแบบเห็นเฉพาะ DM คนเดียว |
| `/dm_action` | ส่งการกระทำหรือคำพูดของตัวละครให้ AI Dungeon Master |
| `/dm_whisper` | ส่งการกระทำลับให้ AI DM ตอบกลับแบบเห็นเฉพาะคุณคนเดียว |
| `/dm_mode` | `[DM/Admin]` เปิด/ปิดโหมด **Auto-DM** (พิมพ์เล่น RP ได้เลย; พิมพ์ `//` นำหน้าเพื่อคุย OOC) |
| `/dm_reload` | `[DM/Admin]` โหลดไฟล์เนื้อเรื่องและแผนที่จาก `content/` ใหม่ทันที |
| `/dm_state` | `[DM/Admin]` ปรับแก้ Eclipse Clock, ตะเกียง, ชื่อเสียงฝ่าย, วัน/เวลา หรือฉากโดยตรง |
| `/dm_char_edit` | `[DM/Admin]` แก้ไข HP, AC, XP, ทอง, Ash-Taint หรือไอเทมของตัวละครใดก็ได้ |
| `/dm_undo` | `[DM/Admin]` ย้อนกลับลบเทิร์นล่าสุดออกจากความจำ DM |
| `/dm_summary` | สรุปเนื้อเรื่องที่ผ่านมาและบันทึกความจำของ DM |
| `/roll` | ทอยลูกเต๋า เช่น `1d20+5`, `adv`, `dis`, `4d6dl1` |

---

## 🧪 รันชุดทดสอบ (Tests)

```powershell
.\.venv\Scripts\pytest.exe -v
```
