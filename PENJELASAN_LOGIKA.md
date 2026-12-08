# Panduan Lengkap Logika Sistem Mesin Tetas IoT

Dokumen ini menjelaskan cara kerja seluruh sistem **Dashboard Mesin Tetas** dan **Kontroler ESP32** dengan bahasa yang sederhana dan mudah dipahami, bahkan jika Anda baru belajar pemrograman atau IoT.

---

## 1. Gambaran Besar: Bagaimana Sistem Ini Bekerja?

Bayangkan sistem ini seperti **3 orang yang saling berkirim pesan lewat grup chat**:

1. **ESP32 (Otak di Mesin Tetas)**
   - Membaca suhu dan kelembapan dari sensor **DHT22**.
   - Mengatur seberapa besar tenaga pemanas (*heater*) menggunakan sinyal **PWM**.
   - Mengirim laporan kondisi terbaru ke grup chat setiap beberapa detik.
2. **Broker MQTT (`broker.emqx.io`)**
   - Bertindak sebagai **"grup chat" / kantor pos** di internet.
   - Semua pesan dari ESP32 maupun dari halaman web lewat sini terlebih dahulu.
3. **Dashboard Web (`index.html` + `monitor.js`)**
   - Tampilan di browser Anda untuk melihat suhu secara *real-time* dan mengirim perintah (Nyalakan/Matikan atau ubah target suhu).

```text
+-------------------+         Kirim data suhu/status         +--------------------+
|                   | -------------------------------------> |                    |
|   ESP32 (Alat)    |                                        |  Broker MQTT       |
|   main.py         | <------------------------------------- |  (broker.emqx.io)  |
|                   |         Kirim perintah ON/OFF/Target   +--------------------+
+-------------------+                                                  ^   |
                                                                       |   |
                                                       Kirim perintah  |   | Terima data
                                                                       |   v
                                                             +--------------------+
                                                             |   Dashboard Web    |
                                                             |   (monitor.js)     |
                                                             +--------------------+
```

---

## 2. Daftar File dan Tugasnya

| File | Tugas Utama |
| :--- | :--- |
| `index.html` | Kerangka halaman web (judul, kartu suhu, tombol, slider target suhu). |
| `monitor-v3.css` | Pengatur tampilan visual (warna, ukuran huruf, tata letak, mode gelap & terang). |
| `monitor.js` | Otak halaman web: menyambung ke MQTT, menampilkan data sensor, mengirim perintah ke ESP32, dan mengatur mode gelap/terang. |
| `prediction-calibration.js` | File referensi tabel kalibrasi PWM permanen hasil uji coba (`PWM_CALIBRATION`) dan batas aman PWM. |
| `esp32_incubator_controller/main.py` | Program MicroPython yang berjalan di dalam chip ESP32 untuk membaca sensor dan mengendalikan pemanas. |
| `mock_device.py` | Alat simulasi di komputer untuk mengetes dashboard tanpa harus menyalakan ESP32 asli. |

---

## 3. Jalur Pesan MQTT (Topik)

Agar pesan tidak tertukar, MQTT memakai **Topik** (seperti nama saluran). Pada proyek ini, ID alat default-nya adalah `advan-penetas-01`, sehingga semua topik diawali dengan `incubator/advan-penetas-01/`:

| Topik | Arah | Isi Pesan |
| :--- | :--- | :--- |
| `.../sensor/state` | ESP32 → Web | Data JSON berisi suhu (`temp_c`), kelembapan (`humidity`), status daya (`power`), target (`setpoint`), nilai PWM (`pwm`), mode (`control_mode`), dan peringatan (`warning`). |
| `.../sensor/availability` | ESP32 → Web | Status apakah ESP32 sedang `online` atau `offline`. |
| `.../control/power` | Web → ESP32 | Perintah menyalakan (`on`) atau mematikan (`off`) sistem pemanas. |
| `.../control/setpoint` | Web → ESP32 | Angka target suhu baru (contoh: `"37.5"`). |
| `.../control/pwm` | Web → ESP32 | Perintah PWM manual (opsional; jika dikirim, ESP32 pindah ke mode `MANUAL`). |

---

## 4. Penjelasan Logika Frontend (`monitor.js`)

### A. Koneksi & Reconnect Otomatis
- Saat halaman dibuka, fungsi `connect()` menyambung ke broker `wss://broker.emqx.io:8084/mqtt` menggunakan library `mqtt-5.10.1.min.js`.
- Jika koneksi gagal atau terputus, fungsi `scheduleReconnect()` otomatis mencoba menyambung ulang setiap **3 detik** (`3000 ms`).

### B. Menerima Data & Mengecek "Kesegaran" Data
- Setiap kali ESP32 mengirim data ke `sensor/state`, fungsi `handleState(message)` memeriksa apakah datanya masuk akal:
  - Suhu harus berada di rentang `-40` sampai `85 °C`.
  - Kelembapan harus di rentang `0` sampai `100 %`.
  - PWM harus di rentang `0` sampai `1023`.
- **Aturan 15 Detik (`fresh()`):** Dashboard menganggap data alat masih aktif (*live*) jika pesan terakhir diterima kurang dari **15 detik** (`15000 ms`) yang lalu. Jika lebih dari 15 detik tidak ada kabar, status alat berubah menjadi *"Data terakhir kedaluwarsa"*.

### C. Prediksi PWM (`recommendedPwm()`)
- Di dalam `monitor.js`, terdapat tabel `PWM_TEMPERATURE_MAP` (rentang `31.9 °C` hingga `38.3 °C`).
- Saat Anda menggeser *slider* target suhu, dashboard menghitung perkiraan nilai PWM yang dibutuhkan menggunakan **interpolasi linear**:
  - Contoh sederhana: jika tabel punya titik `(34.4 °C -> PWM 135)` dan `(34.5 °C -> PWM 150)`, maka jika Anda memilih suhu di tengahnya, nilainya dihitung secara proporsional di antara `135` dan `150`.
  - Nilai yang ditampilkan hanyalah **perkiraan** untuk membantu Anda melihat seberapa besar tenaga yang akan dipakai untuk menahan suhu (*holding*).

### D. Aturan Tombol & Keamanan di Tampilan (`render()`)
1. **Slider & Tombol "Terapkan target & PWM" terkunci saat alat menyala (`ON`)**
   - Anda hanya bisa mengubah target suhu saat alat dalam keadaan **OFF** (atau belum dinyalakan), supaya tidak mengubah target secara tidak sengaja saat pemanas sedang bekerja.
2. **Tombol Darurat OFF (*Emergency OFF*)**
   - Meskipun data sensor dari ESP32 belum masuk atau sedang terlambat, selama browser terhubung ke broker MQTT, tombol **Matikan** tetap bisa ditekan untuk mengirim perintah darurat `off` ke ESP32.

### E. Mengirim Perintah (`command()` & `sendSetpoint()`)
- Saat Anda menekan **Terapkan target & PWM**, `monitor.js` **hanya mengirim angka `setpoint`** ke topik `control/setpoint`.
- **Kenapa tidak ikut mengirim angka PWM?** Karena di program ESP32, menerima pesan di topik `control/pwm` akan memaksa ESP32 masuk ke mode `MANUAL`. Dengan hanya mengirim `setpoint`, ESP32 tetap berada di mode `AUTO` dan menghitung PWM sendiri secara aman.
- Saat Anda menekan **Nyalakan**, dashboard mengirim `setpoint` terlebih dahulu, lalu mengirim perintah `power = "on"`.

### F. Mode Terang & Gelap (`setTheme()` & `initTheme()`)
- Pilihan tema (`dark` atau `light`) disimpan di memori browser (`localStorage` dengan kunci `'incubator-theme'`).
- Saat halaman dimuat ulang, `initTheme()` membaca memori tersebut sehingga tema pilihan Anda tidak hilang.
- Saat tombol di kanan atas diklik, atribut `data-theme` pada tag `<html>` diubah, dan file `monitor-v3.css` otomatis mengganti warna seluruh halaman.

---

## 5. Penjelasan Logika ESP32 (`esp32_incubator_controller/main.py`)

### A. Pengaturan Pin & Hardware
- **Sensor Suhu & Kelembapan (DHT22):** Terhubung ke **GPIO 4**.
- **Pemanas / Heater (PWM):** Terhubung ke **GPIO 18** dengan resolusi 10-bit (`0` sampai `1023`, frekuensi `1000 Hz`).
- **Lampu LED Indikator Wi-Fi:** Terhubung ke **GPIO 2** (berkedip tiap 0,5 detik saat mencari Wi-Fi, menyala terus saat sudah terhubung).

### B. Memori Tersimpan (`incubator_state.json`)
- Ketika Anda menyalakan/mematikan alat atau mengganti target suhu dari web, ESP32 menyimpannya ke file `incubator_state.json` di memori internalnya.
- Jika listrik mati lalu menyala lagi, `load_state()` membaca file tersebut agar target suhu dan status terakhir tetap diingat (jika file belum ada, default-nya adalah **OFF** dengan target **37.5 °C**).

### C. Batas Aman PWM (`set_heater_pwm()`)
- `0` berarti pemanas **mati total**.
- Jika pemanas menyala (`> 0`), nilainya dipaksa minimal **`130`** (`PWM_MIN`) dan maksimal **`1023`** (`PWM_MAX`).
- Tujuannya agar driver/pemanas tidak diberi sinyal terlalu kecil yang membuatnya tidak bekerja efektif atau tidak stabil.

### D. Logika Kontrol Pemanas (`control_heater()`)
Setiap **2 detik** setelah sensor dibaca, ESP32 menjalankan pemeriksaan berurutan dari yang paling penting demi keamanan:

1. **Apakah sistem sedang OFF?**
   - Jika `system_enabled` bernilai `False` → Matikan pemanas (`PWM = 0`).
2. **Apakah sensor rusak/gagal terbaca?**
   - Jika `temperature` kosong (`None`) → Matikan pemanas (`PWM = 0`) agar tidak memanaskan tanpa kendali.
3. **Pengaman Darurat Suhu Terlalu Tinggi (*Overheat*)**
   - Jika `suhu >= setpoint + 1.0 °C` (`EMERGENCY_MARGIN = 1.0`):
     - Aktifkan **`emergency_locked`** dan matikan pemanas (`PWM = 0`) dengan peringatan `"BAHAYA: Suhu terlalu tinggi"`.
     - Pemanas tidak boleh menyala lagi sebelum suhu turun cukup jauh hingga `<= setpoint - 0.2 °C`.
4. **Mode `MANUAL`**
   - Jika Anda mengirim perintah langsung ke topik `control/pwm`, ESP32 memakai nilai `manual_pwm` tersebut, namun tetap otomatis mematikan pemanas jika `suhu >= setpoint`.
5. **Mode `AUTO` (Mode Utama)**
   - **Sudah mencapai target (`suhu >= setpoint`):** Matikan pemanas (`PWM = 0`).
   - **Mencegah nyala-mati terlalu cepat (*Hysteresis*):** Jika pemanas baru saja mati, ia akan menunggu suhu turun setidaknya **`0.2 °C`** di bawah target (`setpoint - 0.2 °C`) sebelum menyala lagi. Ini menjaga komponen tidak cepat rusak.
   - **Masih jauh dari target (`suhu <= setpoint - 0.5 °C`):** Gunakan tenaga penuh (`PWM_MAX = 1023`) agar suhu cepat naik (*Pemanasan maksimum*).
   - **Sudah mendekati target (selisih < `0.5 °C`):** Gunakan fungsi `get_holding_pwm(setpoint)` dari tabel kalibrasi untuk menjaga suhu tetap stabil di sekitar target (*Mode HOLDING*) tanpa melonjak berlebihan.

### E. Siklus Kerja ESP32 (`while True`)
Program ESP32 berjalan terus-menerus dalam satu putaran (*loop*) dengan jeda `20 ms`:
- Memeriksa koneksi Wi-Fi dan memperbarui kedipan LED.
- Memeriksa pesan perintah masuk dari MQTT.
- Jika ada perintah baru yang baru diterima (`state_dirty = True`), kontrol pemanas dan laporan ke dashboard langsung dijalankan seketika.
- Setiap **2 detik** (`SENSOR_INTERVAL = 2`): membaca sensor DHT22 dan menghitung ulang PWM pemanas.
- Setiap **5 detik** (`PUBLISH_INTERVAL = 5`): mengirim laporan suhu, kelembapan, PWM, dan status terbaru ke dashboard web.
