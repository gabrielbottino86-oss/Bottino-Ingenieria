# Build: 2026-12-22-v9
from flask import Flask, request, jsonify, Response
from flask_cors import CORS
import json, os
from datetime import datetime
from pathlib import Path

app = Flask(__name__)
CORS(app)

DATABASE_URL = os.environ.get('DATABASE_URL', '')

# Load HTML from GitHub on startup (bypasses Railway file cache)
HTML_CONTENT = None

def get_html():
    global HTML_CONTENT
    if HTML_CONTENT:
        return HTML_CONTENT
    # Try local file first
    for name in ['index.html', 'app.html']:
        p = Path(__file__).parent / name
        if p.exists():
            HTML_CONTENT = p.read_text('utf-8')
            print(f"HTML loaded from {name}: {len(HTML_CONTENT)} bytes")
            return HTML_CONTENT
    # Fallback
    HTML_CONTENT = '<h1>Error: app.html not found</h1>'
    return HTML_CONTENT

def get_conn():
    if DATABASE_URL:
        import psycopg2
        url = DATABASE_URL.replace('postgres://', 'postgresql://', 1)
        return psycopg2.connect(url), 'pg'
    else:
        import sqlite3
        db_path = Path(__file__).parent / 'datos.db'
        return sqlite3.connect(str(db_path)), 'sqlite'

def init_db():
    try:
        conn, tipo = get_conn()
        cur = conn.cursor()
        if tipo == 'pg':
            cur.execute('''CREATE TABLE IF NOT EXISTS datos (
                id INTEGER PRIMARY KEY,
                contenido TEXT NOT NULL,
                actualizado TIMESTAMP DEFAULT NOW()
            )''')
        else:
            cur.execute('''CREATE TABLE IF NOT EXISTS datos (
                id INTEGER PRIMARY KEY,
                contenido TEXT NOT NULL,
                actualizado TEXT
            )''')
        conn.commit()
        cur.close(); conn.close()
        print(f"[OK] Tabla 'datos' lista ({tipo})")
        return True
    except Exception as e:
        print(f"[ERROR] init_db: {e}")
        return False

init_db()

@app.route('/')
def index():
    html = get_html()
    resp = Response(html, mimetype='text/html; charset=utf-8')
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return resp

@app.route('/logo.png')
def logo():
    from flask import send_file
    logo_path = Path(__file__).parent / 'logo.png'
    if logo_path.exists():
        return send_file(str(logo_path), mimetype='image/png')
    return '', 404

@app.route('/api/load')
def load():
    try:
        conn, tipo = get_conn()
        cur = conn.cursor()
        cur.execute('SELECT contenido FROM datos WHERE id=1')
        row = cur.fetchone()
        cur.close(); conn.close()
        if row:
            print(f"LOAD OK: {len(row[0])} bytes")
            return row[0], 200, {'Content-Type': 'application/json'}
        print("LOAD: vacío")
        return '{}', 200, {'Content-Type': 'application/json'}
    except Exception as e:
        print(f"LOAD ERROR: {e}")
        init_db()
        return '{}', 200, {'Content-Type': 'application/json'}

@app.route('/api/save', methods=['POST', 'OPTIONS'])
def save():
    if request.method == 'OPTIONS':
        return '', 200
    try:
        data = request.get_data(as_text=True)
        parsed = json.loads(data)
        n_pj = len(parsed.get('proyectos', []))
        n_mov = len(parsed.get('movimientos', []))
        conn, tipo = get_conn()
        cur = conn.cursor()
        if tipo == 'pg':
            cur.execute('''INSERT INTO datos (id, contenido, actualizado)
                          VALUES (1, %s, NOW())
                          ON CONFLICT (id) DO UPDATE
                          SET contenido = EXCLUDED.contenido,
                              actualizado = NOW()''', (data,))
        else:
            cur.execute('''INSERT OR REPLACE INTO datos (id, contenido, actualizado)
                          VALUES (1, ?, ?)''', (data, datetime.now().isoformat()))
        conn.commit()
        cur.close(); conn.close()
        print(f"SAVE OK: {n_pj} proyectos, {n_mov} movimientos")
        return jsonify({'ok': True})
    except Exception as e:
        print(f"SAVE ERROR: {e}")
        init_db()
        return jsonify({'ok': False, 'error': str(e)}), 500

@app.route('/api/setup')
def setup():
    ok = init_db()
    try:
        conn, tipo = get_conn()
        cur = conn.cursor()
        cur.execute('SELECT COUNT(*) FROM datos')
        count = cur.fetchone()[0]
        cur.close(); conn.close()
        html = get_html()
        return jsonify({'ok': ok, 'tipo': tipo, 'registros': count, 'html_bytes': len(html.encode())})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)})

@app.route('/health')
def health():
    try:
        conn, tipo = get_conn()
        cur = conn.cursor()
        cur.execute('SELECT COUNT(*) FROM datos')
        count = cur.fetchone()[0]
        cur.close(); conn.close()
        html = get_html()
        return jsonify({'status': 'ok', 'tipo': tipo, 'registros': count, 'html_bytes': len(html.encode())})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 500


# ---- Dólar blue (promedio compra/venta), con caché de 10 minutos ----
_blue_cache = {'t': 0, 'data': None}

def _http_json(url):
    import urllib.request
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read().decode('utf-8'))

@app.route('/api/blue')
def api_blue():
    import time
    force = request.args.get('force') == '1'
    now = time.time()
    if not force and _blue_cache['data'] and now - _blue_cache['t'] < 600:
        return jsonify(_blue_cache['data'])
    data = None
    try:
        d = _http_json('https://dolarapi.com/v1/dolares/blue')
        c, v = float(d['compra']), float(d['venta'])
        data = {'ok': True, 'compra': c, 'venta': v, 'prom': round((c + v) / 2, 2),
                'fecha': d.get('fechaActualizacion'), 'fuente': 'DolarAPI'}
    except Exception as e:
        print('[blue] dolarapi fallo:', e)
    if not data:
        try:
            d = _http_json('https://api.bluelytics.com.ar/v2/latest')
            b = d['blue']
            data = {'ok': True, 'compra': float(b['value_buy']), 'venta': float(b['value_sell']),
                    'prom': round(float(b['value_avg']), 2), 'fecha': d.get('last_update'), 'fuente': 'Bluelytics'}
        except Exception as e:
            print('[blue] bluelytics fallo:', e)
    if data:
        _blue_cache['t'] = now
        _blue_cache['data'] = data
        return jsonify(data)
    if _blue_cache['data']:
        return jsonify(_blue_cache['data'])
    return jsonify({'ok': False})


# ---- Historial del dólar blue (promedio compra/venta por día), caché 6 hs ----
_hist_cache = {}

@app.route('/api/blue-hist')
def api_blue_hist():
    import time
    serie = 'oficial' if request.args.get('serie') == 'oficial' else 'blue'
    desde = request.args.get('desde', '2025-01-01')
    now = time.time()
    c = _hist_cache.get(serie)
    if not (c and c['data'] and now - c['t'] < 21600):
        data = {}
        try:
            arr = _http_json('https://api.bluelytics.com.ar/v2/evolution.json')
            for x in arr:
                if str(x.get('source', '')).lower() != serie:
                    continue
                f = str(x.get('date', ''))[:10]
                b, s_ = float(x.get('value_buy') or 0), float(x.get('value_sell') or 0)
                if f and b > 0 and s_ > 0:
                    # blue: promedio compra/venta; oficial: vendedor (BNA)
                    data[f] = round((b + s_) / 2, 2) if serie == 'blue' else round(s_, 2)
        except Exception as e:
            print('[hist] bluelytics fallo:', e)
        if not data:
            try:
                arr = _http_json('https://api.argentinadatos.com/v1/cotizaciones/dolares/' + serie)
                for x in arr:
                    f = str(x.get('fecha', ''))[:10]
                    b, s_ = float(x.get('compra') or 0), float(x.get('venta') or 0)
                    if f and b > 0 and s_ > 0:
                        data[f] = round((b + s_) / 2, 2) if serie == 'blue' else round(s_, 2)
            except Exception as e:
                print('[hist] argentinadatos fallo:', e)
        if data:
            _hist_cache[serie] = {'t': now, 'data': data}
    c = _hist_cache.get(serie)
    if not c or not c['data']:
        return jsonify({'ok': False})
    return jsonify({'ok': True, 'hist': {k: v for k, v in c['data'].items() if k >= desde}})

# In-memory PDF storage
_pdf_store = {}

@app.route('/api/pdf', methods=['POST'])
def save_pdf():
    import uuid
    html = request.get_data(as_text=True)
    pdf_id = str(uuid.uuid4())[:8]
    _pdf_store[pdf_id] = html
    return jsonify({'ok': True, 'id': pdf_id})

@app.route('/api/pdf/<pdf_id>')
def get_pdf(pdf_id):
    html = _pdf_store.get(pdf_id, '<h1>PDF no encontrado</h1>')
    resp = Response(html, mimetype='text/html; charset=utf-8')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp

@app.route('/api/abrir')
def abrir():
    return jsonify({'ok': False, 'error': 'No disponible en modo nube'})

@app.route('/api/elegir-archivo')
def elegir_archivo():
    return jsonify({'ok': False, 'error': 'No disponible en modo nube'})

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8765))
    print(f"Iniciando en puerto {port}")
    app.run(host='0.0.0.0', port=port, debug=False)
