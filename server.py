#!/usr/bin/env python3
"""Server dashboard mesin tetas + API riwayat suhu berbasis SQLite.

Jalankan dari folder ini:
    python3 server.py [port]

Endpoint:
    GET  /                  -> file statis dashboard
    GET  /api/history       -> 100 titik riwayat terakhir (JSON)
    POST /api/points        -> simpan satu titik telemetry baru
"""
import json
import os
import sqlite3
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'history.db')
MAX_ROWS = 100


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS points (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL,
            temp REAL,
            target REAL,
            humidity REAL,
            pwm INTEGER
        )
        """
    )
    return conn


def prune(conn):
    # Setelah mencapai 100 data, data baru menghapus data lama.
    conn.execute(
        """
        DELETE FROM points
        WHERE id NOT IN (
            SELECT id FROM points ORDER BY id DESC LIMIT ?
        )
        """,
        (MAX_ROWS,),
    )
    conn.commit()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=os.path.dirname(os.path.abspath(__file__)), **kwargs)

    def _send_json(self, payload, status=200):
        body = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.split('?')[0] == '/api/history':
            conn = db()
            try:
                rows = conn.execute(
                    """
                    SELECT ts, temp, target, humidity, pwm
                    FROM points ORDER BY id ASC
                    """
                ).fetchall()
            finally:
                conn.close()
            self._send_json([
                {
                    'ts': r[0],
                    'temp': r[1],
                    'target': r[2],
                    'humidity': r[3],
                    'pwm': r[4],
                }
                for r in rows
            ])
            return
        super().do_GET()

    def do_POST(self):
        if self.path.split('?')[0] != '/api/points':
            self._send_json({'error': 'not found'}, 404)
            return

        try:
            length = int(self.headers.get('Content-Length') or 0)
            payload = json.loads(self.rfile.read(length) or b'{}')
        except (ValueError, json.JSONDecodeError):
            self._send_json({'error': 'invalid json'}, 400)
            return

        def num(value):
            return float(value) if isinstance(value, (int, float)) else None

        conn = db()
        try:
            conn.execute(
                """
                INSERT INTO points (ts, temp, target, humidity, pwm)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    int(time.time() * 1000),
                    num(payload.get('temp')),
                    num(payload.get('target')),
                    num(payload.get('humidity')),
                    int(payload['pwm']) if isinstance(payload.get('pwm'), (int, float)) else None,
                ),
            )
            prune(conn)
            count = conn.execute('SELECT COUNT(*) FROM points').fetchone()[0]
        finally:
            conn.close()

        self._send_json({'ok': True, 'count': count})


if __name__ == '__main__':
    port = int(os.environ.get('PORT') or 5555)
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    print(f'Mesin Tetas dashboard + history API on http://127.0.0.1:{port}')
    print(f'SQLite history: {DB_PATH} (max {MAX_ROWS} rows)')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
