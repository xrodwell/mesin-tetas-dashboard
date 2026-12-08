(() => {
'use strict';

// =====================================================
// MQTT CONFIGURATION
// =====================================================

const $ = id => document.getElementById(id);

const INCUBATOR_ID = 'advan-penetas-01';

// Broker utama: EMQX (wss://broker.emqx.io:8084/mqtt)
// Broker cadangan: HiveMQ (wss://broker.hivemq.com:8884/mqtt)
const MQTT_WEB_ENDPOINT = 'wss://broker.emqx.io:8084/mqtt';

const BASE_TOPIC = `incubator/${INCUBATOR_ID}`;

const STATE_TOPIC = `${BASE_TOPIC}/sensor/state`;
const AVAILABILITY_TOPIC = `${BASE_TOPIC}/sensor/availability`;

const CONTROL_TOPIC = `${BASE_TOPIC}/control`;

const PWM_MIN = 130;
const PWM_MAX = 1023;
const MIN_EFFECTIVE_PWM = 130;


// =====================================================
// PWM HOLDING CALIBRATION
// =====================================================

const PWM_TEMPERATURE_MAP = [
    [31.9, 130],
    [34.1, 130],
    [34.2, 135],
    [34.4, 135],
    [34.5, 150],
    [35.5, 150],
    [35.6, 146],
    [35.7, 145],
    [35.8, 155],
    [35.9, 155],
    [36.0, 155],
    [36.2, 155],
    [36.3, 160],
    [36.5, 160],
    [36.6, 165],
    [36.7, 170],
    [37.9, 170],
    [38.0, 170],
    [38.3, 170]
];


// =====================================================
// FORMAT
// =====================================================

const fmt = new Intl.NumberFormat('id-ID', {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1
});

const deg = value => `${fmt.format(value)} °C`;

const valid = (value, min, max) =>
    typeof value === 'number' &&
    Number.isFinite(value) &&
    value >= min &&
    value <= max;


// =====================================================
// GLOBAL STATE
// =====================================================

let client = null;

let connected = false;
let liveSession = false;
let deviceAvailability = null;

let data = {};

let last = null;

let busy = false;

let reconnectTimer = null;

let targetPanelOpen = false;
let targetPanelStale = false;

// =====================================================
// LIVE CHART STATE
// =====================================================

const CHART_MAX_POINTS = 100;   // jendela riwayat di SQLite (rolling)
let chartRows = [];
let chartRafPending = false;


// =====================================================
// PWM PREDICTION
// =====================================================

function recommendedPwm(temp) {

    const table = PWM_TEMPERATURE_MAP;

    if (!Number.isFinite(temp)) return null;

    if (
        temp < table[0][0] ||
        temp > table[table.length - 1][0]
    ) {
        return null;
    }

    for (let i = 0; i < table.length - 1; i++) {

        const [t1, p1] = table[i];

        const [t2, p2] = table[i + 1];

        if (temp >= t1 && temp <= t2) {

            const ratio = (temp - t1) / (t2 - t1);

            return Math.max(
                PWM_MIN,
                Math.min(
                    PWM_MAX,
                    Math.round(p1 + ratio * (p2 - p1))
                )
            );
        }
    }

    return table[table.length - 1][1];
}


// =====================================================
// HELPER
// =====================================================

function draftTemp() {

    return $('slider')
        ? Number($('slider').value)
        : NaN;
}


function fresh() {

    return (
        connected &&
        liveSession &&
        last !== null &&
        Date.now() - last <= 15000
    );
}


function usable() {

    return (
        fresh() &&
        typeof data.power === 'boolean'
    );
}


function status(id, text, tone) {

    const element = $(id);

    if (!element) return;

    element.textContent = text;

    element.dataset.tone = tone;
}


function notice(text) {

    const element = $('notice');

    if (!element) return;

    element.hidden = false;

    element.textContent = text;
}


// =====================================================
// RENDER PWM PREDICTION
// =====================================================

function renderPrediction() {

    const temp = draftTemp();

    const pwm = recommendedPwm(temp);

    if ($('draft')) {

        $('draft').textContent =
            Number.isFinite(temp)
                ? deg(temp)
                : '--';
    }

    if ($('predictedPwm')) {

        $('predictedPwm').textContent =
            pwm === null
                ? 'Di luar rentang data'
                : `${pwm} / ${PWM_MAX}`;
    }

    if ($('pwmState')) {

        $('pwmState').textContent =
            pwm === null
                ? 'Target di luar rentang kalibrasi'
                : `Perkiraan holding: ${pwm}`;
    }
}


// =====================================================
// RENDER DASHBOARD
// =====================================================

function render() {

    const live = fresh();
    const canEmergencyOff = connected && Boolean(client?.connected);

    const deviceText = live
        ? 'Data masuk'
        : deviceAvailability === 'offline'
            ? 'ESP32 offline'
            : deviceAvailability === 'online'
                ? 'ESP32 online, menunggu data'
                : last !== null
                    ? 'Data terakhir kedaluwarsa'
                    : 'Belum ada data';

    status(
        'device',
        deviceText,
        live ? 'ok' : 'wait'
    );

    if ($('temp')) {

        $('temp').textContent =
            valid(data.temp, -40, 85)
                ? fmt.format(data.temp)
                : '--';
    }

    if ($('humidity')) {

        $('humidity').textContent =
            valid(data.humidity, 0, 100)
                ? `${fmt.format(data.humidity)} %`
                : '--';
    }

    if ($('target')) {

        $('target').textContent =
            valid(data.target, 0, 85)
                ? `${deg(data.target)}${live ? '' : ' (terakhir)'}`
                : '--';
    }

    if ($('actualPwm')) {

        $('actualPwm').textContent =
            Number.isInteger(data.pwm)
                ? `${data.pwm} / ${PWM_MAX}`
                : '--';
    }

    if ($('controlMode')) {

        $('controlMode').textContent =
            data.controlMode || '--';
    }

    if ($('power')) {

        $('power').textContent =
            !live || typeof data.power !== 'boolean'
                ? 'Tidak diketahui'
                : data.power
                    ? 'ON'
                    : 'OFF';
    }

    if (!busy && live && data.warning) {

        notice(`ESP32: ${data.warning}`);
    }

    if ($('last')) {

        $('last').textContent =
            last === null
                ? 'Menunggu pembacaan pertama.'
                : `${live ? 'Diterima pukul' : 'Data terakhir, pukul'} ${
                    new Date(last).toLocaleTimeString('id-ID')
                }`;
    }

    if ($('toggle')) {

        $('toggle').disabled =
            (!usable() && !canEmergencyOff) || busy;

        $('toggle').textContent =
            usable()
                ? (data.power ? 'Matikan' : 'Nyalakan')
                : (canEmergencyOff ? 'Matikan' : 'ON/OFF');
    }

    if ($('slider')) {

        $('slider').disabled =
            !usable() || data.power || busy;
    }

    if ($('apply')) {

        $('apply').disabled =
            !usable() || data.power || busy;
    }

    if ($('controlHint')) {

        $('controlHint').textContent =
            !usable()
                ? (canEmergencyOff
                    ? 'Menunggu data ESP32. Tombol Matikan tetap aktif selama broker terhubung.'
                    : 'Menunggu data sensor dan status ESP32.')
                : data.power
                    ? 'Matikan alat untuk mengubah target.'
                    : 'Atur target kemudian terapkan. ESP32 mengatur PWM otomatis.';
    }

    renderPrediction();
    renderTargetPanel();
}

function openTargetPanel() {

    const temp = draftTemp();
    const pwm = recommendedPwm(temp);

    if ($('customPwm')) {
        $('customPwm').value = String(pwm !== null ? pwm : PWM_MIN);
    }

    targetPanelOpen = true;
    targetPanelStale = false;
    renderTargetPanel();

    if ($('customPwm') && !$('customPwm').disabled) {
        $('customPwm').focus();
    }
}

function markTargetPanelStale() {

    if (!targetPanelOpen || targetPanelStale) return;
    targetPanelStale = true;
    renderTargetPanel();
}

function renderTargetPanel() {

    const panel = $('targetPanel');
    if (!panel) return;

    panel.hidden = !targetPanelOpen;
    panel.classList.toggle('is-stale', targetPanelStale);

    const locked = targetPanelStale || !usable() || data.power || busy;

    if ($('customPwm')) {
        $('customPwm').disabled = locked;
    }
    if ($('sendCustom')) {
        $('sendCustom').disabled = locked;
    }
}


// =====================================================
// MQTT PUBLISH
// =====================================================

function publish(c, subtopic, payload) {

    return new Promise((resolve, reject) => {

        const isEmergencyOff =
            subtopic === 'power' &&
            String(payload) === 'off';

        if (
            client !== c ||
            !c ||
            !c.connected ||
            (!usable() && !isEmergencyOff)
        ) {

            reject(
                new Error('Koneksi atau data perangkat belum tersedia.')
            );

            return;
        }

        let settled = false;

        const done = error => {

            if (settled) return;

            settled = true;

            clearTimeout(timer);

            error
                ? reject(error)
                : resolve();
        };

        const timer = setTimeout(() => {

            done(
                new Error('Broker tidak merespons.')
            );

        }, 5000);

        c.publish(
            `${CONTROL_TOPIC}/${subtopic}`,
            String(payload),
            {
                qos: 0,
                retain: false
            },
            done
        );
    });
}


// =====================================================
// SEND SETPOINT
// =====================================================

async function sendSetpoint(c, temp) {

    if (
        !Number.isFinite(temp) ||
        temp < 25 ||
        temp > 45
    ) {

        throw new Error(
            'Target suhu harus antara 25–45 °C.'
        );
    }

    // Hanya mengirim setpoint.
    // Jangan mengirim PWM karena ESP32 akan
    // berpindah ke mode MANUAL jika menerima PWM.

    await publish(
        c,
        'setpoint',
        temp.toFixed(1)
    );

    return recommendedPwm(temp);
}


async function sendPwm(c, pwm) {

    if (
        !Number.isInteger(pwm) ||
        pwm < 0 ||
        pwm > PWM_MAX
    ) {

        throw new Error(
            `PWM harus bilangan bulat antara 0–${PWM_MAX}.`
        );
    }

    if (pwm > 0 && pwm < MIN_EFFECTIVE_PWM) {

        throw new Error(
            `PWM aktif minimal ${MIN_EFFECTIVE_PWM} (atau 0 untuk mati).`
        );
    }

    await publish(
        c,
        'pwm',
        String(pwm)
    );

    return pwm;
}


// =====================================================
// COMMAND
// =====================================================

async function command(kind) {

    if (busy) return;

    const canEmergencyOff = connected && Boolean(client?.connected);

    if (kind === 'setpoint' && (!usable() || data.power)) return;

    if (kind === 'custom' && (targetPanelStale || !usable() || data.power)) return;

    if (kind === 'toggle' && !usable() && !canEmergencyOff) return;

    const c = client;

    busy = true;

    render();

    notice('Mengirim perintah...');

    try {

        if (kind === 'custom') {

            const rawPwm = $('customPwm')?.value ?? '';
            const pwmValue = rawPwm.trim() === '' ? NaN : Number(rawPwm);

            if (
                !Number.isInteger(pwmValue) ||
                pwmValue < 0 ||
                pwmValue > PWM_MAX
            ) {
                throw new Error(
                    `PWM harus bilangan bulat antara 0–${PWM_MAX}.`
                );
            }

            if (pwmValue > 0 && pwmValue < MIN_EFFECTIVE_PWM) {
                throw new Error(
                    `PWM aktif minimal ${MIN_EFFECTIVE_PWM} (atau 0 untuk mati).`
                );
            }

            if (pwmValue === 0) {
                await sendPwm(c, 0);
                await publish(c, 'power', 'off');
                notice('PWM 0 dikirim dan alat dimatikan.');
            } else {
                // Kirim power ON lebih dulu karena TOPIC_POWER di ESP32
                // mengatur control_mode = "AUTO", lalu TOPIC_PWM
                // langsung mengubahnya ke "MANUAL" dengan nilai PWM ini.
                await publish(c, 'power', 'on');
                const pwm = await sendPwm(c, pwmValue);
                notice(
                    `PWM manual ${pwm}/${PWM_MAX} dikirim dan alat dinyalakan (mode MANUAL).`
                );
            }

        }

        else if (kind === 'setpoint') {

            const temp = draftTemp();

            const pwm = await sendSetpoint(c, temp);

            notice(
                pwm === null
                    ? `Target ${deg(temp)} dikirim.`
                    : `Target ${deg(temp)} dikirim. Perkiraan holding ${pwm}/${PWM_MAX}.`
            );

        }

        else if (!usable() || data.power) {

            await publish(
                c,
                'power',
                'off'
            );

            notice(
                usable()
                    ? 'Perintah OFF dikirim ke ESP32.'
                    : 'Perintah darurat OFF dikirim ke ESP32.'
            );

        }

        else {

            const temp = draftTemp();

            await sendSetpoint(c, temp);

            await publish(
                c,
                'power',
                'on'
            );

            notice(
                `ESP32 menerima perintah ON dengan target ${deg(temp)}.`
            );
        }

    } catch (error) {

        notice(
            `Pengiriman gagal: ${error.message}`
        );

    } finally {

        busy = false;

        render();
    }
}


// =====================================================
// RECEIVE ESP32 TELEMETRY
// =====================================================

function savePoint(snapshot) {

    // Kirim titik terbaru ke server agar disimpan ke SQLite.
    fetch('/api/points', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(snapshot)
    }).catch(() => {});
}


async function pollHistory() {

    try {

        const res = await fetch('/api/history', { cache: 'no-store' });

        if (!res.ok) return;

        const rows = await res.json();

        if (Array.isArray(rows)) {
            chartRows = rows;
            scheduleChartDraw();
        }

    } catch (error) {
        // Server riwayat tidak terjangkau; grafik tetap memakai data terakhir.
    }
}


function scheduleChartDraw() {

    if (chartRafPending) return;

    chartRafPending = true;

    if (typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => {
            chartRafPending = false;
            drawChart();
        });
    } else {
        chartRafPending = false;
        drawChart();
    }
}


function chartColors() {

    const light = document.documentElement.dataset.theme === 'light';

    return {
        temp: light ? '#2563eb' : '#3b82f6',
        target: light ? '#059669' : '#22c55e',
        grid: light ? 'rgba(15,23,42,.10)' : 'rgba(255,255,255,.10)',
        text: light ? '#475569' : '#afb9bf'
    };
}


function drawChart() {

    const canvas = $('liveChart');

    if (!canvas) return;

    const wrap = canvas.parentElement;
    const cssWidth = wrap ? wrap.clientWidth - (parseFloat(getComputedStyle(wrap).paddingLeft) + parseFloat(getComputedStyle(wrap).paddingRight)) : canvas.clientWidth;
    const cssHeight = canvas.clientHeight || 240;

    if (!cssWidth || !cssHeight) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);

    if (canvas.width !== Math.round(cssWidth * dpr) || canvas.height !== Math.round(cssHeight * dpr)) {
        canvas.width = Math.round(cssWidth * dpr);
        canvas.height = Math.round(cssHeight * dpr);
    }

    const ctx = canvas.getContext('2d');

    if (!ctx) return;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssWidth, cssHeight);

    const colors = chartColors();
    const temps = chartRows.map(r => (Number.isFinite(r.temp) ? r.temp : null));
    const hasData = temps.some(v => v !== null);

    if ($('chartEmpty')) {
        $('chartEmpty').hidden = hasData;
    }

    if (!hasData) return;

    const pad = { top: 14, right: 12, bottom: 22, left: 44 };
    const plotW = cssWidth - pad.left - pad.right;
    const plotH = cssHeight - pad.top - pad.bottom;

    if (plotW <= 0 || plotH <= 0) return;

    // Nilai target terakhir untuk garis mendatar statis.
    let targetLine = null;

    for (let i = chartRows.length - 1; i >= 0; i--) {
        if (Number.isFinite(chartRows[i].target)) {
            targetLine = chartRows[i].target;
            break;
        }
    }

    const values = [];

    for (const v of temps) if (v !== null) values.push(v);
    if (targetLine !== null) values.push(targetLine);

    let minY = Math.min(...values);
    let maxY = Math.max(...values);

    if (maxY - minY < 1) {
        const mid = (maxY + minY) / 2;
        minY = mid - 0.5;
        maxY = mid + 0.5;
    }

    const marginY = (maxY - minY) * 0.18;
    minY -= marginY;
    maxY += marginY;

    const slots = Math.max(CHART_MAX_POINTS, temps.length);
    const offset = slots - temps.length;
    const xAt = i => pad.left + (slots <= 1 ? 0 : (i / (slots - 1)) * plotW);
    const yAt = v => pad.top + plotH - ((v - minY) / (maxY - minY)) * plotH;

    // Grid + label sumbu Y
    ctx.font = '11px Plex, Segoe UI, sans-serif';
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'right';

    const steps = 4;

    for (let i = 0; i <= steps; i++) {
        const v = minY + ((maxY - minY) * i) / steps;
        const y = yAt(v);
        ctx.strokeStyle = colors.grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(pad.left, y);
        ctx.lineTo(pad.left + plotW, y);
        ctx.stroke();
        ctx.fillStyle = colors.text;
        ctx.fillText(v.toFixed(1) + '°', pad.left - 8, y);
    }

    // Garis target: mendatar, statis, putus-putus.
    if (targetLine !== null) {
        const y = yAt(targetLine);
        ctx.save();
        ctx.setLineDash([6, 5]);
        ctx.strokeStyle = colors.target;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(pad.left, y);
        ctx.lineTo(pad.left + plotW, y);
        ctx.stroke();
        ctx.restore();
        ctx.fillStyle = colors.target;
        ctx.textAlign = 'right';
        ctx.textBaseline = 'bottom';
        ctx.fillText('Target ' + targetLine.toFixed(1) + '°C', pad.left + plotW - 4, y - 3);
    }

    // Garis suhu realtime: bergerak mengikuti data.
    const pts = [];

    for (let i = 0; i < temps.length; i++) {
        if (temps[i] !== null) {
            pts.push([xAt(offset + i), yAt(temps[i])]);
        }
    }

    if (pts.length === 1) {
        ctx.fillStyle = colors.temp;
        ctx.beginPath();
        ctx.arc(pts[0][0], pts[0][1], 2.5, 0, Math.PI * 2);
        ctx.fill();
    } else if (pts.length > 1) {
        ctx.beginPath();
        ctx.moveTo(pts[0][0], pts[0][1]);
        for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
        ctx.strokeStyle = colors.temp;
        ctx.lineWidth = 2.2;
        ctx.lineJoin = 'round';
        ctx.lineCap = 'round';
        ctx.stroke();

        const [lx, ly] = pts[pts.length - 1];
        ctx.beginPath();
        ctx.arc(lx, ly, 3.2, 0, Math.PI * 2);
        ctx.fillStyle = colors.temp;
        ctx.fill();
    }

    ctx.fillStyle = colors.text;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    ctx.fillText('lebih lama', pad.left, cssHeight - pad.bottom + 6);
    ctx.textAlign = 'right';
    ctx.fillText('sekarang', pad.left + plotW, cssHeight - pad.bottom + 6);
}


function handleState(message) {

    const temp = message?.temp_c;

    const humidity = message?.humidity;

    const target = message?.setpoint;

    const pwm = message?.pwm;

    const power = message?.power;

    const temperature =
        valid(temp, -40, 85)
            ? temp
            : null;

    if (
        temperature === null &&
        typeof power !== 'boolean' &&
        !message?.warning
    ) {

        return;
    }

    data = {

        temp: temperature,

        humidity:
            valid(humidity, 0, 100)
                ? humidity
                : null,

        target:
            valid(target, 0, 85)
                ? target
                : null,

        pwm:
            valid(pwm, 0, PWM_MAX)
                ? Math.round(pwm)
                : null,

        controlMode:
            typeof message?.control_mode === 'string'
                ? message.control_mode
                : null,

        power:
            typeof power === 'boolean'
                ? power
                : null,

        warning:
            typeof message?.warning === 'string'
                ? message.warning
                : ''
    };

    last = Date.now();

    liveSession = true;

    savePoint({
        temp: data.temp,
        target: data.target,
        humidity: data.humidity,
        pwm: data.pwm
    });

    render();

    if (
        data.pwm !== null &&
        data.pwm > 0 &&
        data.pwm < MIN_EFFECTIVE_PWM
    ) {

        notice(
            `PERINGATAN: PWM ${data.pwm} di bawah batas efektif ${MIN_EFFECTIVE_PWM}.`
        );
    }
}


// =====================================================
// MQTT RECONNECT
// =====================================================

function scheduleReconnect() {

    if (reconnectTimer !== null) return;

    reconnectTimer = setTimeout(() => {

        reconnectTimer = null;

        connect();

    }, 3000);
}


// =====================================================
// MQTT CONNECT
// =====================================================

function connect() {

    if (!window.mqtt) {

        status(
            'broker',
            'Library MQTT.js gagal dimuat',
            'wait'
        );

        scheduleReconnect();

        return;
    }

    if (client?.connected) return;

    status(
        'broker',
        'Menghubungkan...',
        'wait'
    );

    const c = window.mqtt.connect(
        MQTT_WEB_ENDPOINT,
        {
            reconnectPeriod: 0,
            connectTimeout: 10000,
            clean: true,

            clientId:
                `dashboard-${INCUBATOR_ID}-${Math.random().toString(16).slice(2, 10)}`
        }
    );

    client = c;

    c.on('connect', () => {

        if (client !== c) return;

        connected = true;

        liveSession = false;

        status(
            'broker',
            'Terhubung',
            'ok'
        );

        render();

        c.subscribe(
            [STATE_TOPIC, AVAILABILITY_TOPIC],
            { qos: 0 },
            error => {

                if (client !== c) return;

                if (error) {

                    status(
                        'device',
                        'Gagal subscribe state',
                        'wait'
                    );
                }
            }
        );
    });


    c.on('message', (channel, bytes, packet) => {

        if (client !== c || !connected) {
            return;
        }

        if (channel === AVAILABILITY_TOPIC) {

            const statusText = bytes.toString().trim().toLowerCase();

            if (statusText === 'online' || statusText === 'offline') {
                deviceAvailability = statusText;
                render();
            }

            return;
        }

        if (
            channel !== STATE_TOPIC ||
            packet?.retain
        ) {

            return;
        }

        try {

            const message = JSON.parse(
                bytes.toString()
            );

            handleState(message);

        } catch (error) {

            console.error(
                'Invalid MQTT payload:',
                error
            );
        }
    });


    c.on('error', error => {

        console.error(
            'MQTT error:',
            error
        );

        const message = error?.message || 'Koneksi MQTT bermasalah.';

        status(
            'broker',
            `Error: ${message}`,
            'wait'
        );

        notice(
            `Error MQTT: ${message}`
        );
    });


    c.on('close', () => {

        if (client !== c) return;

        connected = false;

        liveSession = false;

        deviceAvailability = null;

        client = null;

        status(
            'broker',
            'Terputus',
            'wait'
        );

        if (busy) {

            busy = false;

            notice(
                'Koneksi terputus. Periksa status ESP32.'
            );
        }

        render();

        scheduleReconnect();
    });
}


// =====================================================
// THEME TOGGLE
// =====================================================

function setTheme(theme) {

    const nextTheme = theme === 'light' ? 'light' : 'dark';
    const root = document.documentElement;
    const toggle = $('themeToggle');
    const label = $('themeLabel');
    const icon = $('themeIcon');
    const themeMeta = document.querySelector('meta[name="theme-color"]');

    root.dataset.theme = nextTheme;
    root.style.colorScheme = nextTheme;
    localStorage.setItem('incubator-theme', nextTheme);

    if (themeMeta) {
        themeMeta.setAttribute('content', nextTheme === 'light' ? '#eaf0f3' : '#13181b');
    }
    scheduleChartDraw();
    if (toggle) {
        toggle.setAttribute('aria-pressed', String(nextTheme === 'light'));
        toggle.title = nextTheme === 'dark' ? 'Aktifkan mode terang' : 'Aktifkan mode gelap';
    }
    if (label) label.textContent = nextTheme === 'dark' ? 'Terang' : 'Gelap';
    if (icon) icon.textContent = nextTheme === 'dark' ? '☀' : '☾';
}

function initTheme() {

    const saved = localStorage.getItem('incubator-theme');
    setTheme(saved === 'light' ? 'light' : 'dark');

    if ($('themeToggle')) {
        $('themeToggle').addEventListener('click', () => {
            const current = document.documentElement.dataset.theme || 'dark';
            setTheme(current === 'dark' ? 'light' : 'dark');
        });
    }
}


// =====================================================
// INITIALIZATION
// =====================================================

initTheme();

if (typeof ResizeObserver !== 'undefined') {
    const chartWrap = document.querySelector('.chart-wrap');
    if (chartWrap) {
        new ResizeObserver(() => scheduleChartDraw()).observe(chartWrap);
    }
}
window.addEventListener('resize', scheduleChartDraw);
pollHistory();
setInterval(pollHistory, 2000);
scheduleChartDraw();

if ($('endpoint')) {

    $('endpoint').textContent =
        MQTT_WEB_ENDPOINT;
}

if ($('slider')) {

    $('slider').addEventListener(
        'input',
        () => {
            markTargetPanelStale();
            render();
        }
    );
}

if ($('toggle')) {

    $('toggle').addEventListener(
        'click',
        () => command('toggle')
    );
}

if ($('controls')) {

    $('controls').addEventListener(
        'submit',
        event => {

            event.preventDefault();

            if (!usable() || data.power || busy) return;

            openTargetPanel();
        }
    );
}

if ($('customTargetForm')) {

    $('customTargetForm').addEventListener(
        'submit',
        event => {
            event.preventDefault();
            command('custom');
        }
    );
}

render();

connect();

setInterval(render, 1000);
})();
