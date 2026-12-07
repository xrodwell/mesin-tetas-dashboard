
import network
import time
import machine
import dht
import ujson
import ubinascii
try:
    import usocket as socket
except ImportError:
    import socket

try:
    from umqtt.simple2 import MQTTClient
    HAS_UMQTT_SIMPLE2 = True
except ImportError:
    from umqtt.simple import MQTTClient
    HAS_UMQTT_SIMPLE2 = False


# =====================================================
# 1. WIFI
# =====================================================

WIFI_SSID = "POCO M5"
WIFI_PASSWORD = "miko1234"


# =====================================================
# 2. MQTT
# =====================================================

# Broker utama: broker.emqx.io:1883
# Broker cadangan: broker.hivemq.com:1883 (samakan dengan dashboard)
MQTT_HOST = "broker.emqx.io"
MQTT_PORT = 1883
MQTT_SOCKET_TIMEOUT = 5
MQTT_KEEPALIVE = 60
MQTT_PING_INTERVAL = 30

INCUBATOR_ID = "advan-penetas-01"

BASE_TOPIC = "incubator/" + INCUBATOR_ID

TOPIC_STATE = (BASE_TOPIC + "/sensor/state").encode()
TOPIC_AVAILABILITY = (BASE_TOPIC + "/sensor/availability").encode()
TOPIC_POWER = (BASE_TOPIC + "/control/power").encode()
TOPIC_SETPOINT = (BASE_TOPIC + "/control/setpoint").encode()
TOPIC_PWM = (BASE_TOPIC + "/control/pwm").encode()

STATE_FILE = "incubator_state.json"


# =====================================================
# 3. HARDWARE
# =====================================================

DHT_PIN = 4
HEATER_PWM_PIN = 18
WIFI_LED_PIN = 2

sensor = dht.DHT22(machine.Pin(DHT_PIN))

# LED status Wi-Fi
wifi_led = machine.Pin(WIFI_LED_PIN, machine.Pin.OUT)
wifi_led.value(0)

# PWM heater 10-bit: 0 - 1023
heater = machine.PWM(
    machine.Pin(HEATER_PWM_PIN),
    freq=1000
)

heater.duty(0)


# =====================================================
# 4. PWM CONFIGURATION
# =====================================================

PWM_MIN = 130
PWM_MAX = 1023

PWM_TEMPERATURE_MAP = [
    (31.9, 130),
    (34.1, 130),
    (34.2, 135),
    (34.4, 135),
    (34.5, 150),
    (35.5, 150),
    (35.6, 146),
    (35.7, 145),
    (35.8, 155),
    (35.9, 155),
    (36.0, 155),
    (36.2, 155),
    (36.3, 160),
    (36.5, 160),
    (36.6, 165),
    (36.7, 170),
    (37.9, 170),
    (38.0, 170),
    (38.3, 170)
]


# =====================================================
# 5. SUHU CONFIGURATION
# =====================================================

DEFAULT_SETPOINT = 37.5

HEATING_MARGIN = 0.5
RESTART_MARGIN = 0.2
EMERGENCY_MARGIN = 1.0

SENSOR_INTERVAL = 2
PUBLISH_INTERVAL = 5

WIFI_TIMEOUT = 15000
WIFI_RETRY_INTERVAL = 5000
MQTT_RETRY_INTERVAL = 5000


# =====================================================
# 6. WIFI INTERFACE
# =====================================================

# Matikan AP ESP32 secara eksplisit.
ap = network.WLAN(network.AP_IF)
ap.active(False)

# Hanya gunakan Station Mode.
wlan = network.WLAN(network.STA_IF)
wlan.active(True)


# =====================================================
# 7. GLOBAL VARIABLES
# =====================================================

temperature = None
humidity = None

setpoint = DEFAULT_SETPOINT

system_enabled = False
control_mode = "AUTO"

manual_pwm = PWM_MIN

current_pwm = 0
heater_active = False

emergency_locked = False

warning = "Menunggu sensor"

mqtt_client = None
mqtt_connected = False
state_dirty = False

wifi_connecting = False

wifi_start_time = 0
last_wifi_attempt = 0
last_mqtt_attempt = 0

last_sensor_time = 0
last_publish_time = 0
last_mqtt_ping = 0
last_led_time = 0

wifi_led_state = 0


# =====================================================
# 7b. STATE PERSISTENCE
# =====================================================

def load_state():

    global system_enabled
    global setpoint

    try:

        with open(STATE_FILE, "r") as f:
            saved = ujson.load(f)

        if isinstance(saved, dict):

            saved_power = saved.get("system_enabled")
            if isinstance(saved_power, bool):
                system_enabled = saved_power

            saved_sp = saved.get("setpoint")
            if isinstance(saved_sp, (int, float)) and 25.0 <= saved_sp <= 45.0:
                setpoint = float(saved_sp)

        print("Loaded state: power=", system_enabled, "setpoint=", setpoint)

    except Exception as e:

        print("No saved state (using defaults):", type(e), e)
        system_enabled = False
        setpoint = DEFAULT_SETPOINT


def save_state():

    try:

        data = {
            "system_enabled": system_enabled,
            "setpoint": setpoint
        }

        with open(STATE_FILE, "w") as f:
            ujson.dump(data, f)

    except Exception as e:

        print("Save state error:", type(e), e)


# =====================================================
# 8. PWM FUNCTION
# =====================================================

def set_heater_pwm(value):
    global current_pwm

    value = int(value)

    if value <= 0:
        value = 0
    else:
        value = max(PWM_MIN, min(PWM_MAX, value))

    heater.duty(value)

    current_pwm = value


def get_holding_pwm(target_temp):

    table = PWM_TEMPERATURE_MAP

    if target_temp <= table[0][0]:
        return table[0][1]

    if target_temp >= table[-1][0]:
        return table[-1][1]

    for i in range(len(table) - 1):

        temp1, pwm1 = table[i]
        temp2, pwm2 = table[i + 1]

        if temp1 <= target_temp <= temp2:

            ratio = (
                (target_temp - temp1) /
                (temp2 - temp1)
            )

            pwm = pwm1 + ratio * (pwm2 - pwm1)

            return max(
                PWM_MIN,
                min(PWM_MAX, round(pwm))
            )

    return PWM_MIN


# =====================================================
# 9. WIFI LED INDICATOR
# =====================================================

def update_wifi_led():

    global wifi_led_state
    global last_led_time

    if wlan.isconnected():

        # Wi-Fi terhubung = LED menyala terus.
        wifi_led.value(1)
        wifi_led_state = 1

    else:

        # Wi-Fi belum terhubung = LED berkedip.
        now = time.ticks_ms()

        if time.ticks_diff(now, last_led_time) >= 500:

            last_led_time = now

            wifi_led_state = 1 - wifi_led_state

            wifi_led.value(wifi_led_state)


# =====================================================
# 10. WIFI CONNECTION
# =====================================================

def start_wifi_connection():

    global wifi_connecting
    global wifi_start_time
    global last_wifi_attempt

    now = time.ticks_ms()

    if wlan.isconnected():
        wifi_connecting = False
        return

    if wifi_connecting:
        return

    if time.ticks_diff(now, last_wifi_attempt) < WIFI_RETRY_INTERVAL:
        return

    last_wifi_attempt = now

    try:

        if not wlan.active():
            wlan.active(True)

        # Pastikan interface AP tetap mati.
        ap.active(False)

        print("Scanning / connecting Wi-Fi...")

        wlan.connect(
            WIFI_SSID,
            WIFI_PASSWORD
        )

        wifi_connecting = True
        wifi_start_time = now

    except Exception as e:

        print("Wi-Fi start error:", e)

        wifi_connecting = False


def check_wifi_connection():

    global wifi_connecting

    if wlan.isconnected():

        if wifi_connecting:
            print("Wi-Fi connected!")
            print("IP:", wlan.ifconfig()[0])

        wifi_connecting = False

        return True

    if wifi_connecting:

        elapsed = time.ticks_diff(
            time.ticks_ms(),
            wifi_start_time
        )

        if elapsed >= WIFI_TIMEOUT:

            print("Wi-Fi timeout. status:", wlan.status(), "Retrying...")

            try:
                wlan.disconnect()
            except:
                pass

            wifi_connecting = False

    return False


# =====================================================
# 11. MQTT CALLBACK
# =====================================================

def mqtt_callback(topic, msg, *args):

    global system_enabled
    global setpoint
    global manual_pwm
    global control_mode
    global emergency_locked
    global heater_active
    global warning
    global state_dirty

    try:

        command = msg.decode().strip()

        print(
            "MQTT:",
            topic.decode(),
            command
        )

        # POWER
        if topic == TOPIC_POWER:

            cmd_lower = command.lower()

            if cmd_lower in ("on", "1", "true"):

                changed = not system_enabled
                system_enabled = True
                control_mode = "AUTO"
                state_dirty = True

                if changed:
                    save_state()

                print("System ON - AUTO")

            elif cmd_lower in ("off", "0", "false"):

                changed = system_enabled
                system_enabled = False
                heater_active = False
                set_heater_pwm(0)
                warning = "Sistem OFF"
                state_dirty = True

                if changed:
                    save_state()

                print("System OFF")

        # SETPOINT
        elif topic == TOPIC_SETPOINT:

            new_target = float(command)

            if 25.0 <= new_target <= 45.0:

                changed = (new_target != setpoint)
                setpoint = new_target

                # Setpoint dari dashboard selalu
                # mengembalikan kontrol ke AUTO.
                control_mode = "AUTO"

                emergency_locked = False
                state_dirty = True

                if changed:
                    save_state()

                print("New target:", setpoint)

        # OPTIONAL MANUAL PWM
        elif topic == TOPIC_PWM:

            new_pwm = int(float(command))

            if 0 <= new_pwm <= PWM_MAX:

                manual_pwm = (
                    0 if new_pwm == 0
                    else max(PWM_MIN, new_pwm)
                )

                control_mode = "MANUAL"
                state_dirty = True

                print("Manual PWM:", manual_pwm)

    except Exception as e:

        print("MQTT callback error:", e)


# =====================================================
# 12. MQTT CONNECTION
# =====================================================

def connect_mqtt():

    global mqtt_client
    global mqtt_connected
    global last_mqtt_attempt
    global last_mqtt_ping
    global last_publish_time

    if mqtt_connected:
        return True

    if not wlan.isconnected():
        return False

    now = time.ticks_ms()

    if time.ticks_diff(now, last_mqtt_attempt) < MQTT_RETRY_INTERVAL:
        return False

    last_mqtt_attempt = now

    try:

        addr_info = socket.getaddrinfo(MQTT_HOST, MQTT_PORT)
        print("MQTT DNS:", MQTT_HOST, "->", addr_info[0][4][0])

        client_id = (
            INCUBATOR_ID + "-" +
            ubinascii.hexlify(
                machine.unique_id()
            ).decode()
        )

        if HAS_UMQTT_SIMPLE2:
            client = MQTTClient(
                client_id,
                MQTT_HOST,
                port=MQTT_PORT,
                keepalive=MQTT_KEEPALIVE,
                socket_timeout=MQTT_SOCKET_TIMEOUT
            )
        else:
            # Uji koneksi TCP dengan timeout agar umqtt.simple tidak membeku.
            probe = socket.socket()
            probe.settimeout(MQTT_SOCKET_TIMEOUT)
            try:
                probe.connect(addr_info[0][4])
            finally:
                probe.close()

            client = MQTTClient(
                client_id,
                MQTT_HOST,
                port=MQTT_PORT,
                keepalive=MQTT_KEEPALIVE
            )

        client.set_last_will(TOPIC_AVAILABILITY, b"offline", retain=True)
        client.set_callback(mqtt_callback)

        client.connect()

        client.subscribe(TOPIC_POWER)
        client.subscribe(TOPIC_SETPOINT)
        client.subscribe(TOPIC_PWM)

        client.publish(TOPIC_AVAILABILITY, b"online", retain=True)

        mqtt_client = client
        mqtt_connected = True
        last_mqtt_ping = time.ticks_ms()

        print("MQTT connected!")

        publish_state()
        last_publish_time = time.ticks_ms()

        return True

    except Exception as e:

        print("MQTT connection error:", type(e), e)

        mqtt_client = None
        mqtt_connected = False

        return False


def disconnect_mqtt():

    global mqtt_client
    global mqtt_connected

    mqtt_connected = False

    if mqtt_client is not None:

        try:
            mqtt_client.disconnect()
        except:
            pass

    mqtt_client = None


def check_mqtt():

    global last_mqtt_ping

    if not wlan.isconnected():

        disconnect_mqtt()

        return

    if not mqtt_connected:

        connect_mqtt()

        return

    try:

        for _ in range(4):
            mqtt_client.check_msg()

        now = time.ticks_ms()
        if time.ticks_diff(now, last_mqtt_ping) >= MQTT_PING_INTERVAL * 1000:
            mqtt_client.ping()
            last_mqtt_ping = now

    except Exception as e:

        print("MQTT lost:", type(e), e)

        disconnect_mqtt()


# =====================================================
# 13. SENSOR READING
# =====================================================

def read_sensor():

    global temperature
    global humidity

    try:

        sensor.measure()

        temp = sensor.temperature()
        hum = sensor.humidity()

        if not (-10 <= temp <= 80):
            raise ValueError("Invalid temperature")

        if not (0 <= hum <= 100):
            raise ValueError("Invalid humidity")

        temperature = temp
        humidity = hum

        return True

    except Exception as e:

        print("DHT22 error:", e)

        temperature = None
        humidity = None

        set_heater_pwm(0)

        return False


# =====================================================
# 14. AUTOMATIC HEATER CONTROL
# =====================================================

def control_heater():

    global heater_active
    global emergency_locked
    global warning

    # System OFF
    if not system_enabled:

        set_heater_pwm(0)

        heater_active = False

        warning = "Sistem OFF"

        return

    # Sensor error
    if temperature is None:

        set_heater_pwm(0)

        heater_active = False

        warning = "Sensor error - heater OFF"

        return

    # Emergency temperature
    if temperature >= setpoint + EMERGENCY_MARGIN:

        emergency_locked = True

        heater_active = False

        set_heater_pwm(0)

        warning = "BAHAYA: Suhu terlalu tinggi"

        return

    # Emergency lock
    if emergency_locked:

        if temperature <= setpoint - RESTART_MARGIN:

            emergency_locked = False

        else:

            set_heater_pwm(0)

            heater_active = False

            warning = "Emergency lock aktif"

            return

    # MANUAL MODE
    if control_mode == "MANUAL":

        if temperature >= setpoint:

            set_heater_pwm(0)

            heater_active = False

            warning = "Suhu mencapai target"

            return

        if manual_pwm == 0:

            set_heater_pwm(0)

            heater_active = False

        else:

            set_heater_pwm(manual_pwm)

            heater_active = True

        warning = "Mode MANUAL"

        return

    # AUTO MODE

    # Matikan pemanas ketika suhu mencapai target.
    if temperature >= setpoint:

        heater_active = False

        set_heater_pwm(0)

        warning = "Target tercapai"

        return

    # Hysteresis untuk mencegah ON/OFF terlalu cepat.
    if not heater_active:

        if temperature >= setpoint - RESTART_MARGIN:

            set_heater_pwm(0)

            warning = "Menunggu penurunan suhu"

            return

        heater_active = True

    # Pemanasan maksimum ketika masih jauh dari target.
    if temperature <= setpoint - HEATING_MARGIN:

        set_heater_pwm(PWM_MAX)

        warning = "Pemanasan maksimum"

        return

    # Mode holding ketika mendekati target.
    holding_pwm = get_holding_pwm(setpoint)

    set_heater_pwm(holding_pwm)

    warning = "Mode HOLDING"


# =====================================================
# 15. MQTT TELEMETRY
# =====================================================

def publish_state():

    if not mqtt_connected:
        return

    try:

        payload = {
            "temp_c": temperature,
            "humidity": humidity,
            "power": system_enabled,
            "setpoint": setpoint,
            "pwm": current_pwm,
            "control_mode": control_mode,
            "warning": warning
        }

        mqtt_client.publish(
            TOPIC_STATE,
            ujson.dumps(payload)
        )

    except Exception as e:

        print("MQTT publish error:", e)

        disconnect_mqtt()


# =====================================================
# 16. MAIN PROGRAM
# =====================================================

print("--------------------------------")
print("ESP32 INCUBATOR CONTROLLER")
print("PWM: 0 - 1023")
print("Wi-Fi AP: DISABLED")
print("Wi-Fi LED: GPIO 2")
print("--------------------------------")

# Pastikan heater mati ketika boot.
set_heater_pwm(0)

# Muat status tersimpan (default OFF jika tidak ada/rusak).
load_state()

# Pastikan AP tetap mati.
ap.active(False)

# Mulai koneksi Wi-Fi.
start_wifi_connection()


while True:

    now = time.ticks_ms()

    # ---------------------------------------------
    # WIFI
    # ---------------------------------------------

    check_wifi_connection()

    if not wlan.isconnected():

        start_wifi_connection()

        disconnect_mqtt()

    # ---------------------------------------------
    # WIFI LED
    # ---------------------------------------------

    update_wifi_led()

    # ---------------------------------------------
    # MQTT
    # ---------------------------------------------

    if wlan.isconnected():

        check_mqtt()

        if state_dirty:

            state_dirty = False
            control_heater()
            publish_state()
            last_publish_time = now

    # ---------------------------------------------
    # SENSOR
    # ---------------------------------------------

    if time.ticks_diff(now, last_sensor_time) >= SENSOR_INTERVAL * 1000:

        last_sensor_time = now

        if read_sensor():

            control_heater()

        else:

            heater_active = False

            warning = "Sensor error - heater OFF"

    # ---------------------------------------------
    # MQTT TELEMETRY
    # ---------------------------------------------

    if time.ticks_diff(now, last_publish_time) >= PUBLISH_INTERVAL * 1000:

        last_publish_time = now

        publish_state()

        print(
            "Temp:", temperature,
            "| Target:", setpoint,
            "| PWM:", current_pwm,
            "| Mode:", control_mode,
            "| Warning:", warning
        )

    time.sleep_ms(20)

