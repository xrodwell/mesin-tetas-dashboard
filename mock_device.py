#!/usr/bin/env python
"""Simulator dashboard mesin tetas dengan proteksi PWM minimum.

Jalankan: python mock_device.py [alamat-broker]
Topik yang diuji sama dengan firmware ESP32:
  incubator/control/power, incubator/control/setpoint, incubator/control/pwm
"""
import json
import math
import sys
import time

import paho.mqtt.client as mqtt

BROKER = sys.argv[1] if len(sys.argv) > 1 else "broker.emqx.io"
PORT = 1883
INCUBATOR_ID = "advan-penetas-01"  # Harus sama dengan monitor.js dan main.py.
BASE_TOPIC = f"incubator/{INCUBATOR_ID}"
TELE_TOPIC = f"{BASE_TOPIC}/sensor/state"
CMD_POWER = f"{BASE_TOPIC}/control/power"
CMD_SETPOINT = f"{BASE_TOPIC}/control/setpoint"
CMD_PWM = f"{BASE_TOPIC}/control/pwm"
MIN_EFFECTIVE_PWM = 130
MIN_SETPOINT = 31.9
MAX_SETPOINT = 38.3

state = {"power": False, "setpoint": 37.5, "pwm": 170, "warning": ""}
my_temp = 28.0


def on_connect(client, _userdata, _flags, rc, *_args):
    if rc == 0:
        print(f"[mock] connected to {BROKER}:{PORT}")
        client.subscribe([(CMD_POWER, 1), (CMD_SETPOINT, 1), (CMD_PWM, 1)])
    else:
        print(f"[mock] connect failed rc={rc}")


def on_message(_client, _userdata, message):
    raw = message.payload.decode().strip()
    if message.topic == CMD_POWER:
        if raw.lower() in ("on", "1", "true"):
            if state["pwm"] < MIN_EFFECTIVE_PWM:
                state["power"] = False
                state["warning"] = "pwm_below_minimum"
            else:
                state["power"] = True
                state["warning"] = ""
        elif raw.lower() in ("off", "0", "false"):
            state["power"] = False
            state["warning"] = ""
    elif message.topic == CMD_SETPOINT:
        try:
            value = float(raw)
            if MIN_SETPOINT <= value <= MAX_SETPOINT:
                state["setpoint"] = value
                state["warning"] = ""
            else:
                state["warning"] = "setpoint_out_of_calibration_range"
        except ValueError:
            state["warning"] = "invalid_setpoint"
    elif message.topic == CMD_PWM:
        try:
            value = int(raw)
            if value == 0:
                state["pwm"] = 0
                state["power"] = False
                state["warning"] = ""
            elif MIN_EFFECTIVE_PWM <= value <= 255:
                state["pwm"] = value
                state["warning"] = ""
            else:
                state["power"] = False
                state["pwm"] = 0
                state["warning"] = "pwm_below_minimum"
        except ValueError:
            state["warning"] = "invalid_pwm"
    print(f"[mock] {message.topic}: {raw}; state={state}")


client = mqtt.Client()
client.on_connect = on_connect
client.on_message = on_message
client.connect(BROKER, PORT, 60)
client.loop_start()

time.sleep(1)
t = 0
try:
    while True:
        if state["power"]:
            # Hanya simulator, bukan model fisik kalibrasi.
            my_temp += (state["setpoint"] - my_temp) * 0.08
            my_temp += 0.05 * math.sin(t / 3)
        else:
            my_temp += (28.0 - my_temp) * 0.04
        payload = {
            "temp_c": round(my_temp, 2),
            "humidity": round(62.0 + 2.5 * math.sin(t / 12), 1),
            "power": state["power"],
            "setpoint": state["setpoint"],
            "pwm": state["pwm"] if state["power"] else 0,
            "warning": state["warning"],
        }
        client.publish(TELE_TOPIC, json.dumps(payload), qos=0)
        print(f"[mock] temp={my_temp:.2f} pwm={payload['pwm']} power={payload['power']}")
        t += 2
        time.sleep(2)
except KeyboardInterrupt:
    print("\n[mock] stopped")
finally:
    client.loop_stop()
    client.disconnect()
