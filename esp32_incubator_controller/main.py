"""ESP32 Incubator Controller (MicroPython).

Upload as main.py to the ESP32 with Thonny or mpremote.

MQTT:
- incubator/sensor/state       ESP32 -> dashboard (JSON)
- incubator/control/power      dashboard -> ESP32: on/off
- incubator/control/setpoint   dashboard -> ESP32: 31.9..38.3
- incubator/control/pwm        dashboard -> ESP32: 130..255

Safety: PWM 1..129 is refused. PWM 0 is only used when heater is off.
"""
import gc
import json
import time
import ubinascii
from machine import Pin, PWM, unique_id
import dht
import network
from umqtt.simple import MQTTClient

# ====== EDIT BEFORE UPLOAD ======
WIFI_SSID = "miko"
WIFI_PASSWORD = "miko1234"
# Broker MQTT global EMQX (internet diperlukan pada ESP32).
MQTT_HOST = "broker.emqx.io"
MQTT_PORT = 1883
INCUBATOR_ID = "advan-penetas-01"  # Harus sama dengan monitor.js dan dibuat unik.

DHT_PIN = 4
DHT_TYPE = "DHT22"  # Ganti menjadi "DHT11" jika sensor Anda DHT11
HEATER_PWM_PIN = 18  # Output PWM kontrol berdasarkan suhu DHT.
STATUS_LED_PIN = 2   # LED status Wi-Fi ESP32.
# =================================

BASE_TOPIC = "incubator/" + INCUBATOR_ID
TOPIC_STATE = (BASE_TOPIC + "/sensor/state").encode()
TOPIC_POWER = (BASE_TOPIC + "/control/power").encode()
TOPIC_SETPOINT = (BASE_TOPIC + "/control/setpoint").encode()
TOPIC_PWM = (BASE_TOPIC + "/control/pwm").encode()

MIN_EFFECTIVE_PWM = 130
MAX_PWM = 255
MIN_SETPOINT_C = 31.9
MAX_SETPOINT_C = 38.3
BOOST_OFFSET_C = 1.0
# Saat suhu masih di bawah (target - 1°C), gunakan PWM untuk target + 1°C.
# Booster dihentikan begitu suhu mencapai target - 1°C agar tidak memperbesar overshoot.
PUBLISH_INTERVAL_MS = 2000

# Median PWM hasil data uji untuk setiap 0,1°C dari 31,9 sampai 38,3.
# Nilai <130 tetap ada sebagai catatan data, tetapi tidak pernah diterapkan.
PWM_TABLE = (122, 130, 130, 130, 130, 130, 130, 130, 130, 130,
             130, 130, 130, 130, 130, 130, 130, 130, 128, 128,
             128, 130, 130, 135, 135, 135, 150, 150, 150, 150,
             150, 150, 150, 150, 150, 150, 150, 146, 145, 155,
             155, 155, 155, 155, 160, 160, 160, 165, 170, 170,
             170, 170, 170, 170, 170, 170, 170, 170, 170, 170,
             170, 170, 170, 170, 170)
WIFI_TIMEOUT_MS = 20000
MQTT_RETRY_MS = 3000
DEBUG = True  # Print status to Thonny Shell / serial terminal at 115200 baud.

heater_power = False
requested_pwm = 170  # Nilai manual terakhir dari dashboard; fallback jika sensor gagal.
active_pwm = 0
control_mode = "off"
setpoint_c = 37.5
warning = ""

sensor = dht.DHT22(Pin(DHT_PIN)) if DHT_TYPE == "DHT22" else dht.DHT11(Pin(DHT_PIN))
heater_pwm = PWM(Pin(HEATER_PWM_PIN), freq=5000, duty=0)
status_led = Pin(STATUS_LED_PIN, Pin.OUT)
status_led.value(1)  # Menyala terus selama ESP32 belum tersambung Wi-Fi.
station = network.WLAN(network.STA_IF)
client = None
last_led_toggle_ms = time.ticks_ms()
led_is_on = True


def debug(message):
    """Status runtime visible in Thonny Shell or a serial terminal."""
    if DEBUG:
        print("[INCUBATOR]", message)


def update_wifi_led():
    """Wi-Fi belum terhubung: LED menyala terus. Terhubung: kedip tiap 3 detik."""
    global last_led_toggle_ms, led_is_on
    if not station.isconnected():
        led_is_on = True
        status_led.value(1)
        return
    now = time.ticks_ms()
    if time.ticks_diff(now, last_led_toggle_ms) >= 3000:
        led_is_on = not led_is_on
        status_led.value(1 if led_is_on else 0)
        last_led_toggle_ms = now
        debug("Wi-Fi connected; LED GPIO 2 toggled to {}".format("ON" if led_is_on else "OFF"))


def pwm_for_temperature(temperature_c):
    """Return calibrated PWM for temperature, or None outside the test range."""
    if temperature_c < MIN_SETPOINT_C or temperature_c > MAX_SETPOINT_C:
        return None
    index = int(round((temperature_c - MIN_SETPOINT_C) * 10))
    return PWM_TABLE[index]


def update_control(temperature_c):
    """Two-stage controller requested by the user.

    1) If actual temperature is below target - 1°C, boost using PWM(target + 1°C).
    2) Once actual temperature reaches target - 1°C, return to PWM(target).

    PWM below 130 is never applied. Target+1 is clamped at 38.3°C because
    there is no measured calibration data above that temperature.
    """
    global active_pwm, control_mode, warning
    if not heater_power:
        active_pwm = 0
        control_mode = "off"
        heater_pwm.duty(0)
        debug("control=off pwm=0")
        return

    if temperature_c is None:
        active_pwm = requested_pwm
        control_mode = "fallback_sensor_error"
        heater_pwm.duty(active_pwm)
        debug("DHT read failed; fallback pwm={}".format(active_pwm))
        return

    normal_pwm = pwm_for_temperature(setpoint_c)
    boost_target = min(setpoint_c + BOOST_OFFSET_C, MAX_SETPOINT_C)
    boost_pwm = pwm_for_temperature(boost_target)
    if normal_pwm is None or normal_pwm < MIN_EFFECTIVE_PWM:
        active_pwm = 0
        control_mode = "blocked_target_pwm"
        warning = "target_pwm_below_minimum"
        heater_pwm.duty(0)
        return

    if temperature_c < setpoint_c - BOOST_OFFSET_C:
        if boost_pwm is None or boost_pwm < MIN_EFFECTIVE_PWM:
            # For target 37.5°C, requested boost point 38.5°C is outside data.
            # Use the highest measured safe point (38.3°C), never extrapolate.
            boost_target = MAX_SETPOINT_C
            boost_pwm = pwm_for_temperature(boost_target)
        active_pwm = boost_pwm
        control_mode = "boost_{:.1f}C".format(boost_target)
    else:
        active_pwm = normal_pwm
        control_mode = "hold_{:.1f}C".format(setpoint_c)

    heater_pwm.duty(active_pwm)
    debug("control={} temp={}C target={:.1f}C pwm={}".format(
        control_mode,
        "--" if temperature_c is None else "{:.1f}".format(temperature_c),
        setpoint_c,
        active_pwm,
    ))


def apply_heater():
    """Immediately force safe OFF after power/PWM command changes."""
    if not heater_power:
        update_control(None)


def text(payload):
    return payload.decode().strip().lower()


def set_warning(value):
    global warning
    warning = value


def mqtt_callback(topic, payload):
    """Validate every dashboard command before it reaches the heater."""
    global heater_power, requested_pwm, setpoint_c
    raw = text(payload)
    debug("MQTT command topic={} payload={}".format(topic.decode(), raw))

    if topic == TOPIC_POWER:
        if raw in ("on", "1", "true"):
            if requested_pwm < MIN_EFFECTIVE_PWM:
                heater_power = False
                set_warning("pwm_below_minimum")
            else:
                heater_power = True
                set_warning("")
        elif raw in ("off", "0", "false"):
            heater_power = False
            set_warning("")
        else:
            set_warning("invalid_power_command")

    elif topic == TOPIC_SETPOINT:
        try:
            value = float(raw)
            if MIN_SETPOINT_C <= value <= MAX_SETPOINT_C:
                setpoint_c = value
                set_warning("")
            else:
                set_warning("setpoint_out_of_calibration_range")
        except ValueError:
            set_warning("invalid_setpoint")

    elif topic == TOPIC_PWM:
        try:
            value = int(raw)
            if str(value) != raw or value < 0 or value > MAX_PWM:
                raise ValueError
            if value == 0:
                requested_pwm = 0
                heater_power = False
                set_warning("")
            elif value < MIN_EFFECTIVE_PWM:
                # Critical physical-limit guard: do not energise at PWM 1..129.
                requested_pwm = 0
                heater_power = False
                set_warning("pwm_below_minimum")
            else:
                requested_pwm = value
                set_warning("")
        except ValueError:
            set_warning("invalid_pwm_command")

    apply_heater()
    publish_state()


def reset_wifi_radio():
    """Reset STA interface before reconnecting; fixes ESP32 WiFi internal-state errors."""
    debug("Wi-Fi radio reset")
    try:
        station.disconnect()
    except OSError:
        pass
    station.active(False)
    time.sleep_ms(500)
    station.active(True)
    time.sleep_ms(500)


def connect_wifi():
    # A soft reboot or interrupted previous connection can leave the ESP32
    # station in an internal error state. Reset it before every new attempt.
    if station.isconnected():
        update_wifi_led()
        return
    reset_wifi_radio()
    # Saat scanning/mencoba Wi-Fi, LED GPIO 2 menyala terus.
    status_led.value(1)
    debug("Wi-Fi connecting to SSID={!r}".format(WIFI_SSID))
    try:
        station.connect(WIFI_SSID, WIFI_PASSWORD)
    except OSError as error:
        debug("Wi-Fi connect call failed: {}".format(error))
        raise

    started = time.ticks_ms()
    while not station.isconnected():
        update_wifi_led()
        if time.ticks_diff(time.ticks_ms(), started) >= WIFI_TIMEOUT_MS:
            try:
                station.disconnect()
            except OSError:
                pass
            debug("Wi-Fi failed: timeout after {} ms; status={}".format(
                WIFI_TIMEOUT_MS, station.status()
            ))
            raise OSError("wifi_timeout")
        time.sleep_ms(250)

    # Wi-Fi baru tersambung: mulai fase kedip, dengan jeda 3 detik.
    global last_led_toggle_ms, led_is_on
    led_is_on = True
    status_led.value(1)
    last_led_toggle_ms = time.ticks_ms()
    debug("Wi-Fi connected: ifconfig={}".format(station.ifconfig()))


def mqtt_client_id():
    return b"incubator-" + ubinascii.hexlify(unique_id())


def connect_mqtt():
    global client
    if client is not None:
        try:
            client.disconnect()
        except OSError:
            pass
    debug("MQTT connecting to {}:{}".format(MQTT_HOST, MQTT_PORT))
    client = MQTTClient(mqtt_client_id(), MQTT_HOST, port=MQTT_PORT, keepalive=30)
    client.set_callback(mqtt_callback)
    client.connect()
    client.subscribe(TOPIC_POWER, qos=1)
    client.subscribe(TOPIC_SETPOINT, qos=1)
    client.subscribe(TOPIC_PWM, qos=1)
    debug("MQTT connected; subscribed to {}".format(BASE_TOPIC))
    publish_state()


def sensor_values():
    try:
        sensor.measure()
        return sensor.temperature(), sensor.humidity(), ""
    except OSError:
        return None, None, "sensor_read_failed"


def publish_state():
    if client is None:
        return
    temperature, humidity, sensor_warning = sensor_values()
    # Re-evaluate heater output each sensor cycle using the actual temperature.
    update_control(temperature)
    state_warning = sensor_warning or warning
    payload = {
        "temp_c": temperature,
        "humidity": humidity,
        "power": heater_power,
        "setpoint": round(setpoint_c, 1),
        "pwm": active_pwm,
        "control_mode": control_mode,
        "warning": state_warning,
    }
    client.publish(TOPIC_STATE, json.dumps(payload), retain=False, qos=0)
    debug("telemetry temp={}C hum={}% pwm={} mode={} warning={}".format(
        "--" if temperature is None else "{:.1f}".format(temperature),
        "--" if humidity is None else "{:.1f}".format(humidity),
        active_pwm,
        control_mode,
        state_warning or "none",
    ))


def run():
    global client
    debug("boot: DHT GPIO {}, PWM GPIO {}, status LED GPIO {}".format(
        DHT_PIN, HEATER_PWM_PIN, STATUS_LED_PIN
    ))
    apply_heater()  # Start safely OFF.
    last_publish = time.ticks_ms()
    while True:
        try:
            if not station.isconnected():
                connect_wifi()
            update_wifi_led()
            if client is None:
                connect_mqtt()
            client.check_msg()  # Non-blocking: receives dashboard commands.
            if time.ticks_diff(time.ticks_ms(), last_publish) >= PUBLISH_INTERVAL_MS:
                last_publish = time.ticks_ms()
                publish_state()
                gc.collect()
            time.sleep_ms(50)
        except OSError as error:
            # Keep heater state; retry Wi-Fi/MQTT and show exact failure in serial output.
            debug("connection error: {}. Retrying in {} ms".format(error, MQTT_RETRY_MS))
            client = None
            try:
                station.disconnect()
            except OSError:
                pass
            time.sleep_ms(MQTT_RETRY_MS)


run()
