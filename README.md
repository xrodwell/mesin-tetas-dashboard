# Dashboard Mesin Tetas — Kalibrasi PWM ESP32

Dashboard ini dikembangkan dari `xrodwell/mesin-tetas-dashboard` dan data uji Anda. Dashboard membaca telemetry ESP32 melalui MQTT, mengatur target suhu, menghitung PWM dari tabel prediksi yang tersimpan lokal, lalu mengirim perintah ke ESP32.

> **Penting:** tabel ini adalah kalibrasi untuk perangkat uji Anda. Perubahan heater, kipas, catu daya, posisi sensor, atau suhu ruangan dapat membuat hasilnya berbeda. Pantau suhu nyata sebelum dipakai untuk satu siklus inkubasi penuh.

## Fitur

- Monitoring suhu, kelembapan, status alat, setpoint, dan PWM aktual.
- Target suhu hanya dalam rentang data: **31,9–38,3 °C** dengan langkah **0,1 °C**.
- Prediksi PWM disimpan permanen pada `prediction-calibration.js`; nilai di antara titik data memakai interpolasi.
- Dashboard mengirim dua perintah saat target diterapkan:
  - `incubator/control/setpoint`
  - `incubator/control/pwm`
- **Proteksi fisik PWM minimum 130** di dashboard, simulator, dan firmware ESP32:
  - PWM `1–129` ditolak.
  - PWM `0` hanya untuk kondisi alat mati.
  - Dashboard menampilkan peringatan jika telemetry ESP32 melaporkan PWM di bawah 130.
- Kontrol dua tahap di ESP32: saat suhu aktual masih di bawah `target - 1°C`, heater memakai PWM tabel untuk `target + 1°C`; setelah suhu mencapai `target - 1°C`, PWM kembali ke tabel target untuk menjaga suhu.
- Bila `target + 1°C` melewati data maksimum 38,3 °C (contoh target 37,5 → 38,5), booster memakai PWM titik terukur maksimum **38,3 °C**. Sistem tidak menebak atau mengekstrapolasi PWM di luar data.
- Firmware menolak setpoint di luar tabel kalibrasi.

## Tabel prediksi

Sumber data memiliki 2.376 sampel, suhu 31,9–38,3 °C, dan PWM 8–180. Nilai prediksi adalah median PWM per suhu yang dibulatkan ke 0,1 °C. Seluruh tabel tersedia dalam kode `prediction-calibration.js`.

Rentang praktis hasil uji:

| Suhu | PWM prediksi | Status |
|---:|---:|---|
| 31,9 °C | 122 | **ditolak**: di bawah batas fisik 130 |
| 32,0–33,6 °C | 130 | batas minimum nyala |
| 33,7–33,9 °C | 128 | **ditolak**: di bawah batas fisik 130 |
| 34,0 °C | 130 | batas minimum nyala |
| 34,2–34,3 °C | 135 | dapat diterapkan |
| 34,4 °C | 135 | dapat diterapkan |
| 34,5–35,5 °C | 150 | dapat diterapkan |
| 35,6–35,7 °C | 146 / 145 | dapat diterapkan |
| 35,8–36,2 °C | 155 | dapat diterapkan |
| 36,3–36,5 °C | 160 | dapat diterapkan |
| 36,6 °C | 165 | dapat diterapkan |
| 36,7–38,3 °C | 170 | dapat diterapkan |

## MQTT global (EMQX)

Proyek sudah dikonfigurasi memakai broker publik global **EMQX**:

- Host ESP32/simulator: `broker.emqx.io`
- MQTT TCP: port `1883`
- Dashboard browser: `wss://broker.emqx.io:8084/mqtt`

Broker ini bersifat **publik**. Buat `INCUBATOR_ID` unik dan gunakan nilai yang sama pada `monitor.js`, `main.py`, dan `mock_device.py`. Nilai bawaan sekarang adalah `advan-penetas-01`; sebaiknya ganti sebelum digunakan agar perangkat lain tidak dapat mengirim perintah ke topik Anda.

Contoh bila ID Anda `penetas-advan-2026`, topiknya adalah:

| Topik | Arah | Isi |
|---|---|---|
| `incubator/penetas-advan-2026/sensor/state` | ESP32 → dashboard | JSON telemetry |
| `incubator/penetas-advan-2026/control/power` | dashboard → ESP32 | `on` atau `off` |
| `incubator/penetas-advan-2026/control/setpoint` | dashboard → ESP32 | suhu `31.9`–`38.3` |
| `incubator/penetas-advan-2026/control/pwm` | dashboard → ESP32 | PWM integer `130`–`255` |

Contoh telemetry yang wajib ESP32 kirim:

```json
{
  "temp_c": 37.5,
  "humidity": 66.2,
  "power": true,
  "setpoint": 37.5,
  "pwm": 170,
  "warning": ""
}
```

## Menjalankan dashboard

1. Tidak perlu menjalankan Mosquitto lokal. Dashboard dan ESP32 memakai EMQX global melalui internet.
2. Dari folder ini, jalankan server web:

```bash
python3 server.py
```

Server ini melayani dashboard **dan** API riwayat suhu berbasis SQLite:

| Endpoint | Fungsi |
|---|---|
| `GET /` | File statis dashboard |
| `GET /api/history` | 100 titik riwayat terakhir (JSON) |
| `POST /api/points` | Simpan satu titik telemetry baru |

Riwayat disimpan di `history.db` (tabel `points`). Setelah mencapai **100 baris**, setiap baris baru otomatis menghapus baris paling lama (*rolling window*), sehingga grafik selalu menampilkan 100 data terakhir.

Grafik pada dashboard menampilkan dua garis:

- **Suhu realtime** — garis biru yang bergerak mengikuti data sensor masuk.
- **Target suhu** — garis hijau putus-putus mendatar yang tetap (statis) sesuai setpoint.

Dashboard memuat ulang riwayat setiap **2 detik** dari `/api/history`.

3. Buka `http://localhost:5555`.
4. Dashboard langsung terhubung ke `wss://broker.emqx.io:8084/mqtt`.

Dashboard dapat di-host di mana saja, tetapi untuk kontrol dari luar jaringan laptop harus tetap menjalankan web server atau di-deploy ke hosting HTTPS. Ingat: broker publik tidak cocok untuk data rahasia atau kontrol produksi tanpa autentikasi.

## Program ESP32 — MicroPython

File program ESP32 sekarang adalah:

```text
esp32_incubator_controller/main.py
```

1. Flash ESP32 dengan firmware **MicroPython** terlebih dahulu.
2. Gunakan **Thonny** atau `mpremote` untuk mengunggah file sebagai `main.py` ke filesystem ESP32.
3. Pastikan modul `umqtt.simple` tersedia pada ESP32. Jika belum, dari REPL MicroPython jalankan `import mip; mip.install("umqtt.simple")` ketika ESP32 terhubung internet, atau upload modul `umqtt/simple.py` secara manual.
4. Isi `WIFI_SSID`, `WIFI_PASSWORD`, dan `MQTT_HOST` (IP komputer/Raspberry Pi yang menjalankan Mosquitto).
5. Sesuaikan `DHT_PIN`, `DHT_TYPE`, dan `HEATER_PWM_PIN` dengan rangkaian Anda. Konfigurasi sekarang memakai GPIO DHT, GPIO PWM, dan GPIO 2 sebagai LED status Wi-Fi: LED menyala terus ketika mencari/menyambungkan Wi-Fi dan berkedip tiap 3 detik setelah Wi-Fi terhubung.
6. Reset ESP32 setelah file terunggah; `main.py` berjalan otomatis saat boot.
7. Untuk debug, buka Shell Thonny atau serial terminal pada **115200 baud**. Program menampilkan proses boot, status Wi-Fi, alamat IP, koneksi MQTT, command yang diterima, data DHT, PWM aktif, mode kontrol, dan error koneksi.

File mempertahankan proteksi: perintah PWM `1–129` memaksa heater mati dan mengirim warning `pwm_below_minimum`.

**Jangan hubungkan heater langsung ke pin ESP32.** Gunakan MOSFET/SSR/driver yang sesuai dengan tegangan dan arus heater, plus sekering dan proteksi suhu hardware independen.

## Uji tanpa hardware

Pasang `paho-mqtt`, lalu jalankan:

```bash
python -m pip install paho-mqtt
python mock_device.py 127.0.0.1
```

Simulator mengikuti aturan yang sama: PWM 1–129 mematikan alat dan mengirim warning.
