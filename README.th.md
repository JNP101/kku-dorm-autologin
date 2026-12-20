# KKU Dorm Auto-Login (Self-Healing Edition)

> 🌐 **Language:** [English](README.md) | **ภาษาไทย**

สคริปต์ช่วยล็อกอินเน็ตหอพักมหาวิทยาลัยขอนแก่น (KKU Dormitory Captive Portal) อัตโนมัติแบบ **24/7** ใช้ได้กับเน็ตหอพักที่ใช้ระบบ MikroTik Hotspot + RADIUS (`login.kku.ac.th`) โดยไม่ต้องเปิดเบราว์เซอร์มากดล็อกอินใหม่ทุกวัน

> **จุดเด่น:** ใช้แค่ Python 3 มาตรฐานที่ติดมากับ Linux อยู่แล้ว **ไม่ต้องติดตั้ง library เพิ่ม (`pip install` ไม่ต้องใช้)**

---

## ทำไมต้องใช้สคริปต์นี้?

ปกติเน็ตหอพัก มข. จะตัด session ทุกๆ 24 ชั่วโมง (หรือตอนไฟตก/เน็ตกระตุก) ซึ่งมักเจอปัญหา 3 อย่าง:
1. **ต้องคอยเปิดหน้าเว็บล็อกอินใหม่เอง** เวลาโดนตัดตอนเที่ยงคืนหรือกำลังไม่อยู่ห้อง
2. **ติด Ghost Session (`Incorrect Username or Password`)** — แม้รหัสจะถูก แต่ฝั่ง `login.kku.ac.th` ยังค้าง session เก่าอยู่ ทำให้ล็อกอินซ้ำไม่ผ่านจนกว่าจะเข้าไปกด Clear Session เอง
3. **เน็ตแกว่งสั้นๆ** — ตัวเช็กทั่วไปอาจเข้าใจผิดว่าเน็ตหลุดแล้วสั่ง logout ตัวเองซ้ำๆ

สคริปต์นี้แก้ทั้ง 3 ปัญหาให้อัตโนมัติด้วยระบบ **Self-Healing**:
- **Dual Health Check**: เช็กเน็ตผ่านทั้ง Google (`gstatic.com/generate_204`) และ Cloudflare (`cp.cloudflare.com/generate_204`) ต้องไม่ผ่านติดกัน 3 รอบถึงจะถือว่าหลุดจริง (ไม่หลุดตามอาการสะดุดแวบเดียว)
- **3-Step MikroTik + RADIUS Handshake**: จำลองขั้นตอนล็อกอิน 3 จังหวะเหมือนเบราว์เซอร์จริง (`Gateway -> login.kku.ac.th -> Gateway Callback`)
- **Auto-Purge Ghost Session**: ถ้าล็อกอินรอบแรกไม่ผ่าน จะเข้าไปล้าง session ค้างที่ `login.kku.ac.th/session` แล้วล็อกอินซ้ำทันที
- **Progressive Backoff**: ถ้าเน็ต/ไฟเบอร์ต้นทางล่มยาว จะหน่วงเวลาแบบไต่ระดับ (`30s -> 60s -> 120s -> 300s`) เพื่อไม่ให้ยิงถี่จนโดน server บล็อก

---

## ภาพรวมการทำงาน

### 1. การต่อใช้งานในหอพัก (Network Setup)

ต่อสาย LAN จากพอร์ตหอพักเข้า **Wi-Fi Router ของเรา** (โหมด Router/NAT ปกติ) แล้วรันสคริปต์นี้ไว้บนเครื่องที่ต่ออยู่หลัง Router (เช่น คอมพิวเตอร์, Mini PC, Raspberry Pi หรือ VM/LXC) เนื่องจากฝั่งหอพักจะเห็น Router ของเราเป็น IP เดียว พอเครื่องนั้นล็อกอินผ่าน **มือถือและโน้ตบุ๊กทุกเครื่องที่เกาะ Wi-Fi เดียวกันก็จะออกเน็ตได้ 24 ชม. ทันที** ครับ

![Network Setup](assets/network-setup.png)

### 2. ขั้นตอน Self-Healing ของสคริปต์

![Workflow Diagram](assets/workflow-diagram.png)

<details>
<summary>ดูแผนภาพ Flowchart แบบละเอียด (Mermaid)</summary>

```mermaid
flowchart TD
    A[เช็กเน็ตทุก 5 วินาที] -->|ผ่าน Google หรือ Cloudflare 204| A
    A -->|ไม่ผ่านติดกัน 3 รอบ| B[รอ 10 วินาทีให้เน็ตนิ่ง]
    B --> C[ยิงล็อกอิน 3-Step Handshake]
    C --> D{ออกเน็ตได้ไหม?}
    D -->|ได้| A
    D -->|ไม่ได้ / ติด Ghost Session| E[เข้า login.kku.ac.th ล้าง Session เก่า]
    E -->|ล้างสำเร็จ| F[ล็อกอินใหม่อีกครั้งทันที]
    F --> G{ออกเน็ตได้ไหม?}
    G -->|ได้| A
    G -->|ยังไม่ได้| H["หน่วงเวลา 30s -> 60s -> 120s -> 300s"]
    H --> A
```

</details>

---

## สิ่งที่ต้องเตรียมก่อนเริ่ม

- **ใช้ได้ทุกระบบ:** Windows, macOS หรือ Linux (Ubuntu / Debian / Raspberry Pi OS / Arch / Proxmox LXC) ที่ต่อเน็ตหอพัก มข.
- **Python 3.8+** (`python` บน Windows, `python3` บน Linux/macOS)
- `git` (หรือกด Download ZIP จากหน้า GitHub ได้เลย)
- รหัสนักศึกษา และรหัสผ่าน KKU Net ของตัวเอง

> **ทริค:** ถ้าอยากให้เน็ต Wi-Fi ทั้งห้องใช้ได้ 24 ชม. แนะนำให้รันบนเครื่องที่เปิดตลอด (เช่น Raspberry Pi / Mini PC / VM) แต่ถ้ารันบนโน้ตบุ๊ก Windows/macOS ส่วนตัว มันก็จะคอยต่อเน็ตให้เครื่องนั้นอัตโนมัติตลอดเวลาที่เปิดใช้งานอยู่ครับ

---

## เวอร์ชันแอป Desktop (GUI + System Tray)

ถ้าไม่อยากแก้ไฟล์ `.env` หรือเปิด Terminal เอง สามารถใช้ `kku_autologin_gui.py` หรือโหลดไฟล์โปรแกรมสำเร็จรูปจากหน้า **Releases** ได้เลย:

- **ไฟล์สำเร็จรูปในหน้า Releases:**
  - **Windows:** `KKU-AutoLogin.exe`
  - **Linux:** `kku-autologin-linux`
  - **macOS:** รันจากซอร์สโค้ดด้วย `python3 kku_autologin_gui.py`
- **ความสามารถในแอป:** มีปุ่ม **Auto-Detect** หา Gateway/`nacXX` อัตโนมัติ, แจ้งเตือนเข้า Discord/Slack **Webhook** (ทางเลือก), พับลง **System Tray**, และติ๊ก **Start with Windows** ได้ในตัว
- **รันจากซอร์สโค้ด:**
  ```bash
  pip install -r requirements-gui.txt   # ทางเลือก: เพิ่มไอคอน System Tray มุมจอ
  python kku_autologin_gui.py
  ```

---

## ติดตั้งด่วนด้วยคำสั่งเดียว (Linux & macOS)

```bash
curl -fsSL https://raw.githubusercontent.com/JNP101/kku-dorm-autologin/main/install.sh | bash
```

สคริปต์จะถามรหัสนักศึกษา/รหัสผ่าน (ซ่อนตอนพิมพ์), ตรวจหา Gateway/`nacXX` ให้อัตโนมัติ, และติดตั้งเป็น service เบื้องหลังให้เอง (`systemd` บน Linux, `launchd` บน macOS)

- **ถอนการติดตั้ง:** `curl -fsSL https://raw.githubusercontent.com/JNP101/kku-dorm-autologin/main/install.sh | bash -s -- --uninstall`
- **Windows:** โหลด `KKU-AutoLogin.exe` จาก [Releases ล่าสุด](https://github.com/JNP101/kku-dorm-autologin/releases/latest)
- ถ้าอยากติดตั้งเองทีละขั้นหรือ build จากซอร์สโค้ด ดูคู่มือด้านล่างได้เลยครับ

---

## คู่มือติดตั้งทีละขั้น (สำหรับมือใหม่)

### ขั้นที่ 1: ดาวน์โหลดโปรเจกต์ลงเครื่อง

เปิด Terminal แล้วพิมพ์คำสั่งนี้:

```bash
git clone https://github.com/JNP101/kku-dorm-autologin.git
cd kku-dorm-autologin
```

### ขั้นที่ 2: เช็ก Gateway IP และ Hostname ของหอตัวเอง

แต่ละหอใน มข. อาจใช้เลข `nacXX` หรือ IP Gateway ต่างกัน (ค่าเริ่มต้นใน `.env.example` คือ `10.9.11.2` และ `nac11.kku.ac.th`)

> **หมายเหตุ:** เวลาเปิดหน้าล็อกอินในเบราว์เซอร์ปกติ ตัว Gateway ของหอจะ redirect ตรงไปที่ `https://login.kku.ac.th` ทันที ทำให้ในช่อง URL จะเห็นเป็น `login.kku.ac.th` แทนที่จะค้างอยู่ที่ `nacXX.kku.ac.th`

วิธีเช็กค่าจริงของหอตัวเองมี 3 วิธีง่ายๆ ครับ:

- **วิธีที่ 1 (Terminal ตอนยังไม่ได้ล็อกอิน):**
  ```bash
  curl -I http://neverssl.com
  ```
  ดูบรรทัด `Location:` จะเห็น redirect แรกจาก Gateway ของหอพักก่อนส่งต่อไป `login.kku.ac.th` หรือเช็ก IP Gateway ด้วยคำสั่ง `ip route | grep default`
- **วิธีที่ 2 (Browser DevTools / หน้า Status):**
  กด `F12` -> แท็บ **Network** ก่อนล็อกอินเพื่อดู redirect แรก หรือหลังล็อกอินแล้วลองเปิด `https://<GATEWAY_IP>/status` (เช่น `https://10.9.11.2/status`) แล้วดู Page Source จะเห็นชื่อ `nacXX.kku.ac.th` ของหอนั้นๆ
- **วิธีที่ 3 (ลองใช้ค่าเริ่มต้นก่อน):**
  ลองใส่ `KKU_GATEWAY_IP=10.9.11.2` และ `KKU_PORTAL_HOST=nac11.kku.ac.th` ดูก่อน ถ้าทดสอบในขั้นที่ 4 แล้วล็อกอินผ่านก็ใช้ค่านี้ได้เลยครับ

### ขั้นที่ 3: สร้างไฟล์ `.env` เพื่อใส่รหัสผ่าน

คัดลอกไฟล์ตัวอย่าง `.env.example` มาเป็น `.env` แล้วเปิดแก้ไข:

- **Linux / macOS:**
  ```bash
  cp .env.example .env
  nano .env
  ```
- **Windows (PowerShell):**
  ```powershell
  Copy-Item .env.example .env
  notepad .env
  ```

แก้ค่าให้ตรงกับบัญชีและหอพักของคุณ:

```env
KKU_USERNAME=69xxxxxxxx
KKU_PASSWORD=รหัสผ่านของคุณ
KKU_GATEWAY_IP=10.9.11.2
KKU_PORTAL_HOST=nac11.kku.ac.th
KKU_CENTRAL_URL=https://login.kku.ac.th
```

> **วิธีบันทึกใน `nano`:** กด `Ctrl + O` -> กด `Enter` -> กด `Ctrl + X` เพื่อออก  
> **สำคัญ:** ไฟล์ `.env` ถูกใส่ไว้ใน `.gitignore` แล้ว เพื่อป้องกันไม่ให้เผลออัปโหลดรหัสผ่านขึ้น GitHub

### ขั้นที่ 4: ทดสอบรันด้วยมือก่อน (Test Run)

ลองรันสคริปต์ดูก่อนว่าทำงานผ่านไหม:

```bash
# Linux / macOS
python3 kku_autologin.py

# Windows (PowerShell / CMD)
python kku_autologin.py
```

ถ้าปกติจะขึ้นข้อความประมาณนี้:
```text
🚀 KKU Autonomous Auto-Relogin (Self-Healing Edition) [gateway=10.9.11.2, host=nac11.kku.ac.th]
```
ถ้าตอนนั้นเน็ตยังไม่ได้ล็อกอิน สคริปต์จะต่อให้อัตโนมัติภายใน ~15 วินาทีแล้วขึ้น:
```text
[22:23:02] ⚡ Connection lost! Waiting 10s for network to stabilize...
-> ✅ Success! Internet is reachable.
```
เมื่อทดสอบผ่านแล้ว กด `Ctrl + C` เพื่อหยุดชั่วคราว แล้วไปขั้นที่ 5 เพื่อตั้งให้รันอัตโนมัติในพื้นหลังครับ

### ขั้นที่ 5: ตั้งค่าให้รันอัตโนมัติในพื้นหลัง

เลือกทำตามระบบปฏิบัติการที่คุณใช้:

#### แบบที่ A: Linux (`systemd` — แนะนำสำหรับรัน 24/7)

ขั้นตอนนี้จะทำให้สคริปต์เปิดทำงานเองอัตโนมัติทุกครั้งที่เปิดเครื่อง/ไฟดับแล้วติดใหม่:

1. ย้ายโฟลเดอร์ไปไว้ที่ `/opt/kku-dorm-autologin` และล็อกสิทธิ์ไฟล์ `.env` ให้ปลอดภัย:
   ```bash
   sudo mkdir -p /opt/kku-dorm-autologin
   sudo cp kku_autologin.py .env /opt/kku-dorm-autologin/
   sudo chmod 600 /opt/kku-dorm-autologin/.env
   ```

2. คัดลอกไฟล์ service ไปที่ `/etc/systemd/system/` แล้วสั่งเปิดใช้งาน:
   ```bash
   sudo cp systemd/kku-autologin.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now kku-autologin
   ```

3. ตรวจสอบสถานะการทำงาน:
   ```bash
   sudo systemctl status kku-autologin
   ```
   ถ้าขึ้น `Active: active (running)` สีเขียว แปลว่าเรียบร้อยแล้วครับ!

#### แบบที่ B: Windows (Task Scheduler)

1. เปิดโปรแกรม **Task Scheduler** (ค้นหาจาก Start Menu) -> กด **Create Task...**
2. แท็บ **General**: ตั้งชื่อ `KKU Auto-Login` แล้วเลือก **Run whether user is logged on or not** (หรือ **Run only when user is logged on**)
3. แท็บ **Triggers**: กด **New...** -> เลือก Begin the task เป็น **At startup** (หรือ **At log on**)
4. แท็บ **Actions**: กด **New...** -> เลือก Action เป็น **Start a program**:
   - **Program/script:** `pythonw.exe` (รันเงียบๆ ไม่มีหน้าต่างจอดำ หรือใช้ `python.exe` ถ้าอยากเห็น log)
   - **Add arguments:** `kku_autologin.py`
   - **Start in:** `C:\path\to\kku-dorm-autologin` (ใส่ path โฟลเดอร์ที่มี `kku_autologin.py` และ `.env`)
5. แท็บ **Settings**: เอาติ๊กถูกหน้า *Stop the task if it runs longer than 3 days* ออก -> กด **OK**

#### แบบที่ C: macOS (`launchd`)

สร้างไฟล์ `~/Library/LaunchAgents/com.kku.autologin.plist` โดยชี้ `ProgramArguments` ไปที่ `/usr/bin/python3` และ `/path/to/kku-dorm-autologin/kku_autologin.py` พร้อมตั้ง `KeepAlive` เป็น `true` จากนั้นรัน:
```bash
launchctl load ~/Library/LaunchAgents/com.kku.autologin.plist
```

### ขั้นที่ 6: (ทางเลือก) ติดตั้ง Cron Watchdog สำรอง

เผื่อกรณีที่ service หยุดทำงานโดยไม่คาดคิด สามารถตั้ง cron ให้เช็กซ้ำทุก 15 นาทีได้:

```bash
sudo cp scripts/kku-watchdog.sh /usr/local/bin/kku-watchdog.sh
sudo chmod +x /usr/local/bin/kku-watchdog.sh
```
จากนั้นเพิ่มบรรทัดนี้ใน `sudo crontab -e`:
```cron
*/15 * * * * /usr/local/bin/kku-watchdog.sh
```

---

## คำสั่งดู Log และดูแลระบบประจำวัน

- **ดู log แบบเรียลไทม์:**
  ```bash
  sudo journalctl -u kku-autologin -f
  ```
- **ดู log ย้อนหลัง 50 บรรทัดล่าสุด:**
  ```bash
  sudo journalctl -u kku-autologin -n 50 --no-pager
  ```
- **รีสตาร์ทหลังแก้รหัสผ่านใน `/opt/kku-dorm-autologin/.env`:**
  ```bash
  sudo systemctl restart kku-autologin
  ```

---

## แก้ปัญหาเบื้องต้น (FAQ)

<details>
<summary><b>ขึ้นว่า <code>Incorrect Username or Password</code> ทั้งที่ใส่รหัสถูก</b></summary>

1. เช็กว่าใส่ `KKU_USERNAME` และ `KKU_PASSWORD` ใน `.env` ถูกต้อง (ไม่มีเว้นวรรคเกิน)
2. ถ้าปกติเคยต่อผ่านมาก่อน มักเกิดจาก **Ghost Session** ค้างที่ระบบกลาง ซึ่งสคริปต์จะวิ่งไปล้างที่ `login.kku.ac.th/session` ให้อัตโนมัติใน 3 วินาทีถัดไป
3. ถ้าเกิดตอนไฟเบอร์หอเพิ่งซ่อมเสร็จ ระบบหลังบ้านอาจกำลังซิงค์ข้อมูล สคริปต์จะหน่วงเวลา (`30s -> 60s -> 120s -> 300s`) แล้วลองใหม่ให้เอง

</details>

<details>
<summary><b>ขึ้นว่า <code>Missing KKU_USERNAME or KKU_PASSWORD</code></b></summary>

ยังไม่ได้สร้างไฟล์ `.env` หรือวางไฟล์ `.env` ไว้คนละโฟลเดอร์กับ `kku_autologin.py` ให้เช็กว่าทำขั้นที่ 3 และ 5 ครบแล้ว

</details>

<details>
<summary><b>ไม่รู้ว่าหอตัวเองใช้ <code>nacXX.kku.ac.th</code> ตัวไหน</b></summary>

เพราะเบราว์เซอร์จะ redirect ตรงไปหน้า `https://login.kku.ac.th` ทันที ให้เช็กด้วยคำสั่ง `curl -I http://neverssl.com` ตอนยังไม่ล็อกอิน หรือดู redirect แรกใน Browser DevTools (`F12` -> แท็บ Network) หรือเปิดดู Page Source ของ `https://<GATEWAY_IP>/status` หลังล็อกอินแล้วครับ

</details>

---

## ข้อควรระวังและสิทธิ์การใช้งาน

- โปรเจกต์นี้สร้างขึ้นเพื่ออำนวยความสะดวกในการเชื่อมต่ออินเทอร์เน็ตสำหรับบัญชีผู้ใช้ของตนเองในหอพัก มข. โดยจำลองการล็อกอินตามขั้นตอนปกติของระบบเท่านั้น
- **ห้ามอัปโหลดไฟล์ `.env` หรือรหัสผ่านส่วนตัวขึ้น GitHub เด็ดขาด**
- เผยแพร่ภายใต้สัญญาอนุญาต [MIT License](LICENSE)
