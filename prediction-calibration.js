/*
 * Tabel kalibrasi permanen dari data analisis terbaru.
 * Setiap nilai adalah median PWM pada setiap suhu (dibulatkan 0,1 °C).
 * Prediksi di bawah 130 tetap dicatat agar jejak data asli terjaga,
 * tetapi ditolak oleh isEffectivePwm() karena perangkat tidak menyala andal.
 *
 * Hanya berlaku untuk inkubator, kipas, heater, sensor, dan catu daya
 * yang sama seperti saat pengambilan data. Nilai antar-titik diinterpolasi.
 */
'use strict';
const MIN_EFFECTIVE_PWM = 130;
const MAX_SAFE_PWM = 255;
const CALIBRATION_RANGE = Object.freeze({ minTemp: 31.9, maxTemp: 38.3 });

/* Dibangkitkan dari data analisis; jangan ganti dengan rumus linear. */
const PWM_CALIBRATION = Object.freeze([
  [31.9, 122], [32.0, 130], [32.1, 130], [32.2, 130], [32.3, 130],
  [32.4, 130], [32.5, 130], [32.6, 130], [32.7, 130], [32.8, 130],
  [32.9, 130], [33.0, 130], [33.1, 130], [33.2, 130], [33.3, 130],
  [33.4, 130], [33.5, 130], [33.6, 130], [33.7, 128], [33.8, 128],
  [33.9, 128], [34.0, 130], [34.1, 130], [34.2, 135], [34.3, 135],
  [34.4, 135], [34.5, 150], [34.6, 150], [34.7, 150], [34.8, 150],
  [34.9, 150], [35.0, 150], [35.1, 150], [35.2, 150], [35.3, 150],
  [35.4, 150], [35.5, 150], [35.6, 146], [35.7, 145], [35.8, 155],
  [35.9, 155], [36.0, 155], [36.1, 155], [36.2, 155], [36.3, 160],
  [36.4, 160], [36.5, 160], [36.6, 165], [36.7, 170], [36.8, 170],
  [36.9, 170], [37.0, 170], [37.1, 170], [37.2, 170], [37.3, 170],
  [37.4, 170], [37.5, 170], [37.6, 170], [37.7, 170], [37.8, 170],
  [37.9, 170], [38.0, 170], [38.1, 170], [38.2, 170], [38.3, 170]
]);

function recommendedPwm(tempC) {
  const temp = Number(tempC);
  if (!Number.isFinite(temp) || temp < CALIBRATION_RANGE.minTemp || temp > CALIBRATION_RANGE.maxTemp) return null;
  for (let i = 1; i < PWM_CALIBRATION.length; i += 1) {
    const [leftT, leftPwm] = PWM_CALIBRATION[i - 1];
    const [rightT, rightPwm] = PWM_CALIBRATION[i];
    if (temp <= rightT) {
      const ratio = (temp - leftT) / (rightT - leftT);
      return Math.round(leftPwm + ratio * (rightPwm - leftPwm));
    }
  }
  return PWM_CALIBRATION[PWM_CALIBRATION.length - 1][1];
}

function isEffectivePwm(pwm) {
  return Number.isInteger(Number(pwm)) && Number(pwm) >= MIN_EFFECTIVE_PWM && Number(pwm) <= MAX_SAFE_PWM;
}
