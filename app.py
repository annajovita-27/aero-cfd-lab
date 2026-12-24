"""NACA 0012 educational web app with authenticated per-user case storage."""
import csv
import io
import math
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from functools import wraps
from flask import Flask, jsonify, request, send_file, send_from_directory, session
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash, check_password_hash

ROOT = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get('DATABASE_PATH', os.path.join(ROOT, 'cases.db'))
IS_PROD = (
    os.environ.get('APP_ENV', '').lower() == 'production'
    or os.environ.get('FLASK_ENV', '').lower() == 'production'
    or any(os.environ.get(k) for k in ('RENDER', 'FLY_APP_NAME', 'RAILWAY_ENVIRONMENT', 'KOYEB_APP_NAME', 'PYTHONANYWHERE_DOMAIN'))
)
_secret = os.environ.get('SECRET_KEY', '')
if IS_PROD and len(_secret) < 32:
    raise RuntimeError('SECRET_KEY (at least 32 characters) must be set in production.')
_cookie_env = os.environ.get('COOKIE_SECURE')
COOKIE_SECURE = (_cookie_env != '0') if IS_PROD else (_cookie_env == '1')
app = Flask(__name__, static_folder='static', static_url_path='/static')
if IS_PROD or os.environ.get('TRUST_PROXY') == '1':
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config.update(SECRET_KEY=_secret or secrets.token_hex(32),
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                  SESSION_COOKIE_SECURE=COOKIE_SECURE,
                  PREFERRED_URL_SCHEME='https' if COOKIE_SECURE else 'http',
                  MAX_CONTENT_LENGTH=16 * 1024)
RATE_LIMITS = {'login': (10, 300), 'register': (5, 3600)}
FIELDS = ['alpha','velocity','density','chord','reynolds','mach','cl0','pg','cl','cd','ld','q','lift','drag']
ISA_T = 288.15
ISA_P = 101325.0
ISA_GAMMA = 1.4
ISA_R = 287.0
ISA_RHO = ISA_P / (ISA_R * ISA_T)
ISA_A = math.sqrt(ISA_GAMMA * ISA_R * ISA_T)
PG_MACHS = (0.3, 0.5, 0.7)
ALL_MACHS = (0.3, 0.5, 0.7, 0.8, 0.85)
M_CR = 0.64
DATA_DIR = os.path.join(ROOT, 'data')
DAT_PATH = os.path.join(DATA_DIR, 'naca0012.dat')
CP_CSV_PATH = os.path.join(DATA_DIR, 'NACA0012_PG_Results.csv')
SU2_DIR = os.path.join(DATA_DIR, 'su2')
SU2_CASES = {'M080': 0.80, 'M085': 0.85}
SU2_IMAGES = ('mach_contour.png', 'pressure_contour.png', 'velocity_contour.png')


def _clean_row(raw):
    return {k.strip().strip('"').lower(): (v.strip() if isinstance(v, str) else v) for k, v in raw.items() if k}


def load_su2_case(label):
    mach = SU2_CASES[label]
    case_dir = os.path.join(SU2_DIR, label)
    hist_path = os.path.join(case_dir, 'history.csv')
    surf_path = os.path.join(case_dir, 'surface_flow.csv')
    vtu_path = os.path.join(case_dir, 'flow.vtu')
    images = [f'/api/su2/{label}/image/{img}' for img in SU2_IMAGES if os.path.isfile(os.path.join(case_dir, img))]
    image_map = {img.replace('_contour.png', ''): f'/api/su2/{label}/image/{img}'
                 for img in SU2_IMAGES if os.path.isfile(os.path.join(case_dir, img))}
    base = {
        'case': label, 'mach': mach, 'source': f'SU2 (data/su2/{label})',
        'available': False, 'status': 'Not yet simulated',
        'has_history': os.path.isfile(hist_path),
        'has_surface': os.path.isfile(surf_path),
        'has_volume': os.path.isfile(vtu_path),
        'images': image_map, 'image_count': len(images),
        'cl': None, 'cd': None, 'residual_drop': None,
        'cl_span': None, 'cd_span': None, 'iterations': 0,
        'history': None, 'surface': None, 'cp_crit': cp_critical(mach),
    }
    if not os.path.isfile(hist_path):
        return base
    iters, rho, cls, cds = [], [], [], []
    with open(hist_path, 'r', encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        for idx, raw in enumerate(reader):
            row = _clean_row(raw)
            it_raw = row.get('inner_iter') or row.get('time_iter') or row.get('iter')
            rho_raw = row.get('rms[rho]') or row.get('rms_rho') or row.get('rms_density')
            cl_raw = row.get('cl')
            cd_raw = row.get('cd')
            try:
                it_v = float(it_raw) if it_raw not in (None, '') else float(idx)
                rho_v = float(rho_raw)
                cl_v = float(cl_raw)
                cd_v = float(cd_raw)
            except (TypeError, ValueError):
                continue
            if all(math.isfinite(x) for x in (it_v, rho_v, cl_v, cd_v)):
                iters.append(it_v); rho.append(rho_v); cls.append(cl_v); cds.append(cd_v)
    if not rho:
        base['status'] = 'Not yet simulated'
        base['message'] = 'history.csv has no valid RMS[Rho]/CL/CD rows.'
        return base
    res_drop = rho[0] - rho[-1]
    tail = max(20, len(cls) // 5)
    enough = len(cls) >= 20
    cl_span = (max(cls[-tail:]) - min(cls[-tail:])) if enough else None
    cd_span = (max(cds[-tail:]) - min(cds[-tail:])) if enough else None
    res_ok = res_drop >= 4.0
    cl_ok = enough and cl_span <= 1e-3
    cd_ok = enough and cd_span <= 5e-4
    converged = res_ok and cl_ok and cd_ok
    surface = None
    if os.path.isfile(surf_path):
        pts = []
        with open(surf_path, 'r', encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            for raw in reader:
                row = _clean_row(raw)
                xr = row.get('x') or row.get('x/c')
                yr = row.get('y') or row.get('y/c')
                cpr = row.get('pressure_coefficient') or row.get('cp')
                try:
                    xv = float(xr)
                    yv = float(yr) if yr not in (None, '') else None
                    if cpr not in (None, ''):
                        cpv = float(cpr)
                    else:
                        rho_s = float(row['density'])
                        if rho_s <= 0:
                            continue
                        mx = float(row['momentum_x'])
                        my = float(row['momentum_y'])
                        energy = float(row['energy'])
                        p_static = 0.4 * (energy - (mx**2 + my**2) / (2.0 * rho_s))
                        cpv = (p_static - 101325.0) / (0.5 * 1.4 * 101325.0 * mach**2)
                except (KeyError, TypeError, ValueError):
                    continue
                if math.isfinite(xv) and math.isfinite(cpv):
                    pts.append((xv, yv, cpv))
        if pts:
            if all(p[1] is not None for p in pts):
                upper = sorted([{'x': p[0], 'y': p[2]} for p in pts if p[1] >= 0], key=lambda d: d['x'])
                lower = sorted([{'x': p[0], 'y': p[2]} for p in pts if p[1] < 0], key=lambda d: d['x'])
            else:
                le_idx = min(range(len(pts)), key=lambda i: pts[i][0])
                upper = sorted([{'x': p[0], 'y': p[2]} for p in pts[:le_idx + 1]], key=lambda d: d['x'])
                lower = sorted([{'x': p[0], 'y': p[2]} for p in pts[le_idx:]], key=lambda d: d['x'])
            surface = {'upper': upper, 'lower': lower, 'row_count': len(pts)}
    # Downsample history for compact charting while preserving endpoints.
    step = max(1, len(iters) // 300)
    idx_list = sorted(set(list(range(0, len(iters), step)) + [len(iters) - 1]))
    base.update({
        'available': True,
        'status': 'Converged' if converged else 'Not converged',
        'checks': {'residual_drop_ge_4': res_ok, 'cl_stable': cl_ok, 'cd_stable': cd_ok},
        'iterations': len(iters),
        'cl': cls[-1], 'cd': cds[-1],
        'residual_drop': res_drop,
        'cl_span': cl_span, 'cd_span': cd_span,
        'history': {'iter': [iters[i] for i in idx_list], 'rms_rho': [rho[i] for i in idx_list],
                    'cl': [cls[i] for i in idx_list], 'cd': [cds[i] for i in idx_list]},
        'surface': surface,
    })
    return base


def naca0012_yt(x):
    return 5.0 * 0.12 * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4)


def cp_critical(mach):
    return (2.0 / (ISA_GAMMA * mach**2)) * (
        ((2.0 + (ISA_GAMMA - 1.0) * mach**2) / (ISA_GAMMA + 1.0)) ** (ISA_GAMMA / (ISA_GAMMA - 1.0)) - 1.0
    )


def load_cp_csv():
    if not os.path.isfile(CP_CSV_PATH):
        return {'available': False, 'status': 'Not yet simulated',
                'message': 'data/NACA0012_PG_Results.csv not found — Not yet simulated.',
                'x_col': None, 'columns': [], 'upper': {}, 'lower': {}}
    with open(CP_CSV_PATH, 'r', encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        headers = [h.strip() for h in (reader.fieldnames or []) if h and h.strip()]
        if not headers:
            return {'available': False, 'status': 'Not yet simulated',
                    'message': 'CSV header is empty.', 'x_col': None, 'columns': [], 'upper': {}, 'lower': {}}
        x_col = next((h for h in headers if h.lower() in ('x', 'x/c', 'xc', 'x_over_c', 'x_c')), None)
        if x_col is None:
            x_col = next((h for h in headers if 'x' in h.lower()), headers[0])
        val_cols = [h for h in headers if h != x_col]
        parsed = []
        for raw in reader:
            row = {k.strip(): (v.strip() if isinstance(v, str) else v) for k, v in raw.items() if k}
            try:
                xv = float(row[x_col])
            except (KeyError, TypeError, ValueError):
                continue
            if not math.isfinite(xv):
                continue
            entry = {'x': xv}
            for col in val_cols:
                try:
                    yv = float(row[col])
                    entry[col] = yv if math.isfinite(yv) else None
                except (KeyError, TypeError, ValueError):
                    entry[col] = None
            parsed.append(entry)
    if not parsed:
        return {'available': False, 'status': 'Not yet simulated',
                'message': 'No numeric rows found in data/NACA0012_PG_Results.csv.',
                'x_col': x_col, 'columns': val_cols, 'upper': {}, 'lower': {}}
    # Order is TE -> upper -> LE -> lower -> TE; LE is at minimum x.
    le_idx = min(range(len(parsed)), key=lambda i: parsed[i]['x'])
    upper_rows = sorted(parsed[:le_idx + 1], key=lambda r: r['x'])
    lower_rows = sorted(parsed[le_idx:], key=lambda r: r['x'])
    upper = {c: [{'x': r['x'], 'y': r[c]} for r in upper_rows if r.get(c) is not None] for c in val_cols}
    lower = {c: [{'x': r['x'], 'y': r[c]} for r in lower_rows if r.get(c) is not None] for c in val_cols}
    active_cols = [c for c in val_cols if upper[c] or lower[c]]
    return {'available': True, 'status': 'XFOIL / Theory (PG)',
            'source': 'data/NACA0012_PG_Results.csv',
            'x_col': x_col, 'columns': active_cols, 'upper': upper, 'lower': lower,
            'row_count': len(parsed)}


def connection():
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


def setup_database():
    os.makedirs(os.path.dirname(os.path.abspath(DB)), exist_ok=True)
    with connection() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS users (
             id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
             password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user',
             created_at TEXT NOT NULL)''')
        cols = {row['name'] for row in conn.execute('PRAGMA table_info(users)').fetchall()}
        if 'email' not in cols:
            conn.execute('ALTER TABLE users ADD COLUMN email TEXT')
        conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users (email) WHERE email IS NOT NULL')
        conn.execute('''CREATE TABLE IF NOT EXISTS cases (
             id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
             created_at TEXT NOT NULL,
             alpha REAL, velocity REAL, density REAL, chord REAL, reynolds REAL, mach REAL,
             cl0 REAL, pg REAL, cl REAL, cd REAL, ld REAL, q REAL, lift REAL, drag REAL)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS rate_limits (
             bucket TEXT NOT NULL, client_key TEXT NOT NULL, ts REAL NOT NULL)''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_rate_limits ON rate_limits (bucket, client_key, ts)')
        admin_name = os.environ.get('ADMIN_USERNAME','').strip().lower()
        admin_password = os.environ.get('ADMIN_PASSWORD','')
        admin_email = os.environ.get('ADMIN_EMAIL','').strip().lower() or None
        if admin_name and len(admin_password) >= 12:
            existing_admin = conn.execute("SELECT id FROM users WHERE role='admin' LIMIT 1").fetchone()
            exists = conn.execute('SELECT id FROM users WHERE username=?',(admin_name,)).fetchone()
            if not existing_admin and not exists:
                conn.execute('INSERT INTO users (username,email,password_hash,role,created_at) VALUES (?,?,?,?,?)',
                             (admin_name,admin_email,generate_password_hash(admin_password),'admin',timestamp()))


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def body():
    data = request.get_json(silent=True)
    if not isinstance(data,dict):
        raise ValueError('Expected JSON object.')
    return data


def parse_inputs(data):
    p = {}
    for name in ('alpha','chord','reynolds','mach'):
        if name not in data or isinstance(data[name],bool):
            raise ValueError(f'Missing or invalid {name}.')
        try: p[name] = float(data[name])
        except (ValueError,TypeError,OverflowError): raise ValueError(f'{name} must be numeric.')
        if not math.isfinite(p[name]): raise ValueError(f'{name} must be finite.')
    if not -10 <= p['alpha'] <= 10: raise ValueError('Angle must be -10 to 10 degrees.')
    for name, hi in [('chord',100)]:
        if not 0 < p[name] <= hi: raise ValueError(f'{name} must be > 0 and <= {hi}.')
    if not 1000 <= p['reynolds'] <= 1e9: raise ValueError('Reynolds must be 1000 to 1 billion.')
    if not any(math.isclose(p['mach'], m, abs_tol=1e-9) for m in ALL_MACHS):
        raise ValueError('Mach must be 0.30, 0.50, 0.70, 0.80 or 0.85.')
    p['mach'] = next(m for m in ALL_MACHS if math.isclose(p['mach'], m, abs_tol=1e-9))
    p['velocity'] = p['mach'] * ISA_A
    p['density'] = ISA_RHO
    return p


def calculate(p,mach=None):
    mach = p['mach'] if mach is None else mach
    velocity = mach * ISA_A
    density = ISA_RHO
    q = 0.5 * density * velocity**2
    warnings = []
    if mach in PG_MACHS:
        cl0 = 2 * math.pi * math.radians(p['alpha'])
        pg = 1 / math.sqrt(1 - mach**2)
        cl = cl0 * pg
        # Illustrative drag curve only (not a validated project result).
        cd = .008 + .004 * math.sqrt(1e6 / p['reynolds']) + .012 * cl**2
        ld = (cl / cd) if cd else None
        lift = q * p['chord'] * cl
        drag = q * p['chord'] * cd
        status = 'Theory (PG)'
        if mach > M_CR:
            warnings.append(f'Mach {mach:.2f} is above critical Mach (Mcr ≈ {M_CR:.2f}); Prandtl-Glauert is outside its valid subcritical regime.')
    else:
        cl0 = None
        pg = None
        cl = None
        cd = None
        ld = None
        lift = None
        drag = None
        status = 'requires SU2'
        warnings.append(f'Mach {mach:.2f} is transonic: no linear theory CL/CD applies; requires SU2.')
    return {**p, 'mach': mach, 'velocity': velocity, 'density': density, 'a': ISA_A,
            'cl0': cl0, 'pg': pg, 'cl': cl, 'cd': cd, 'ld': ld,
            'q': q, 'lift': lift, 'drag': drag, 'status': status,
            'drag_label': 'illustrative', 'warnings': warnings}


def curves(p):
    angles=[-10+i*.5 for i in range(41)]
    outputs=[calculate({**p,'alpha':a}) for a in angles]
    machs=[0.3,0.5,0.7,0.8,0.85]
    cl0_base=2*math.pi*math.radians(p['alpha'])
    return {'angles':angles,'cls':[r['cl'] for r in outputs],
            'cds':[r['cd'] for r in outputs],
            'machs':machs,'mach_cl0':[cl0_base if m in PG_MACHS else None for m in machs],
            'mach_cl':[cl0_base/math.sqrt(1-m**2) if m in PG_MACHS else None for m in machs],
            'cp_crit':cp_critical(p['mach'])}


EMAIL_RE = re.compile(r'^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$')


def current_user():
    uid=session.get('uid')
    if not uid: return None
    with connection() as conn:
        row=conn.execute('SELECT id,username,email,role FROM users WHERE id=?',(uid,)).fetchone()
    return dict(row) if row else None


def login_required(f):
    @wraps(f)
    def wrapper(*args,**kwargs):
        if not current_user(): return jsonify(error='Log in to save or view your cases.'),401
        return f(*args,**kwargs)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*args,**kwargs):
        user=current_user()
        if not user: return jsonify(error='Login required.'),401
        if user['role']!='admin': return jsonify(error='Administrator access only.'),403
        return f(*args,**kwargs)
    return wrapper


def check_rate_limit(bucket):
    limit, window = RATE_LIMITS[bucket]
    now = time.time()
    cutoff = now - window
    key = request.remote_addr or 'unknown'
    with connection() as conn:
        conn.execute('DELETE FROM rate_limits WHERE bucket=? AND ts<?', (bucket, cutoff))
        rows = conn.execute(
            'SELECT ts FROM rate_limits WHERE bucket=? AND client_key=? ORDER BY ts ASC',
            (bucket, key),
        ).fetchall()
        if len(rows) >= limit:
            retry_after = max(1, int(window - (now - rows[0]['ts'])))
            return False, retry_after
        conn.execute('INSERT INTO rate_limits (bucket, client_key, ts) VALUES (?,?,?)', (bucket, key, now))
    return True, 0


@app.after_request
def security_headers(resp):
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    resp.headers.setdefault('X-Frame-Options', 'DENY')
    resp.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    return resp


@app.before_request
def check_csrf():
    # CSRF protection for cookie-authenticated JSON mutations.
    if request.method in ('POST','PUT','PATCH','DELETE'):
        if request.headers.get('X-CSRF-Token') != session.get('csrf') or not session.get('csrf'):
            return jsonify(error='Security token missing. Refresh the page.'),403


@app.get('/')
def index(): return send_from_directory(app.static_folder,'index.html')

@app.get('/api/session')
def session_info():
    if not session.get('csrf'): session['csrf']=secrets.token_urlsafe(32)
    return jsonify(user=current_user(),csrf=session['csrf'])

@app.post('/api/register')
def register():
    allowed, retry_after = check_rate_limit('register')
    if not allowed:
        resp = jsonify(error='Too many registration attempts. Please try again later.')
        resp.headers['Retry-After'] = str(retry_after)
        return resp, 429
    try:
        data=body()
        username=str(data.get('username','')).strip().lower()
        email_raw=str(data.get('email','') or '').strip().lower()
        email=email_raw or None
        password=data.get('password','')
        if not re.fullmatch('[a-z0-9_]{3,30}',username):
            raise ValueError('Username: 3-30 lowercase letters, numbers or underscores.')
        if email is not None and (len(email) > 254 or not EMAIL_RE.fullmatch(email)):
            raise ValueError('Please enter a valid email address.')
        if not isinstance(password,str) or not 12 <= len(password) <= 128:
            raise ValueError('Password must be 12-128 characters.')
        with connection() as conn:
            cur=conn.execute('INSERT INTO users (username,email,password_hash,role,created_at) VALUES (?,?,?,?,?)',
                             (username,email,generate_password_hash(password),'user',timestamp()))
            uid=cur.lastrowid
        session.clear();session['uid']=uid;session['csrf']=secrets.token_urlsafe(32)
        return jsonify(user={'id':uid,'username':username,'email':email,'role':'user'},csrf=session['csrf']),201
    except sqlite3.IntegrityError as exc:
        msg = 'Email ID is already registered.' if 'email' in str(exc).lower() else 'Username is taken.'
        return jsonify(error=msg),409
    except ValueError as exc: return jsonify(error=str(exc)),400

@app.post('/api/login')
def login():
    allowed, retry_after = check_rate_limit('login')
    if not allowed:
        resp = jsonify(error='Too many login attempts. Please try again later.')
        resp.headers['Retry-After'] = str(retry_after)
        return resp, 429
    try: data=body()
    except ValueError as exc: return jsonify(error=str(exc)),400
    password=data.get('password','')
    if not isinstance(password,str): return jsonify(error='Invalid credentials.'),401
    login_by=str(data.get('login_by','')).strip().lower()
    email=str(data.get('email','') or '').strip().lower()
    username=str(data.get('username','') or '').strip().lower()
    with connection() as conn:
        if login_by == 'email' or (email and not username):
            if not email or not EMAIL_RE.fullmatch(email):
                return jsonify(error='Invalid credentials.'),401
            row=conn.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
        else:
            row=conn.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
    if not row or not check_password_hash(row['password_hash'],password):
        return jsonify(error='Invalid credentials.'),401
    session.clear();session['uid']=row['id'];session['csrf']=secrets.token_urlsafe(32)
    return jsonify(user={'id':row['id'],'username':row['username'],'email':row['email'],'role':row['role']},csrf=session['csrf'])

@app.post('/api/logout')
def logout():
    session.clear()
    return jsonify(ok=True)

@app.post('/api/analyze')
@login_required
def analyze():
    try:
        p=parse_inputs(body())
        return jsonify(results=calculate(p),curves=curves(p))
    except ValueError as exc: return jsonify(error=str(exc)),400

@app.get('/api/geometry')
@login_required
def geometry():
    n = 120
    xs = [0.5 * (1.0 - math.cos(math.pi * i / n)) for i in range(n + 1)]
    upper = [{'x': x, 'y': naca0012_yt(x)} for x in xs]
    lower = [{'x': x, 'y': -naca0012_yt(x)} for x in xs]
    dat_points = None
    dat_available = False
    if os.path.isfile(DAT_PATH):
        pts = []
        with open(DAT_PATH, 'r', encoding='utf-8-sig') as f:
            for line in f:
                parts = line.strip().split()
                if len(parts) >= 2:
                    try:
                        pts.append({'x': float(parts[0]), 'y': float(parts[1])})
                    except ValueError:
                        continue
        if pts:
            dat_points = pts
            dat_available = True
    return jsonify(
        source='Theory (NACA 0012 equation)',
        formula='yt = 5*0.12*(0.2969*sqrt(x) - 0.1260*x - 0.3516*x^2 + 0.2843*x^3 - 0.1015*x^4)',
        max_thickness_pct=round(max(2.0 * pt['y'] for pt in upper) * 100.0, 2),
        upper=upper, lower=lower,
        dat_available=dat_available,
        dat_source='data/naca0012.dat' if dat_available else None,
        dat_status='Loaded' if dat_available else 'Not yet provided',
        dat_points=dat_points,
    )

@app.get('/api/cp')
@login_required
def cp_data():
    return jsonify(load_cp_csv())

@app.get('/api/su2')
@login_required
def su2_results():
    return jsonify({label: load_su2_case(label) for label in SU2_CASES})

@app.get('/api/su2/<case>/image/<name>')
@login_required
def su2_image(case, name):
    if case not in SU2_CASES or name not in SU2_IMAGES:
        return jsonify(error='Invalid SU2 image.'), 404
    path = os.path.join(SU2_DIR, case, name)
    if not os.path.isfile(path):
        return jsonify(error='Not yet simulated.'), 404
    dl = request.args.get('download') == '1'
    return send_file(path, mimetype='image/png', as_attachment=dl, download_name=f'{case}_{name}' if dl else None)

DOWNLOAD_FILES = {
    'naca0012_dat': (DAT_PATH, 'text/plain', 'naca0012.dat'),
    'pg_csv': (CP_CSV_PATH, 'text/csv', 'NACA0012_PG_Results.csv'),
    'su2_m080_history': (os.path.join(SU2_DIR, 'M080', 'history.csv'), 'text/csv', 'SU2_M080_history.csv'),
    'su2_m080_surface': (os.path.join(SU2_DIR, 'M080', 'surface_flow.csv'), 'text/csv', 'SU2_M080_surface_flow.csv'),
    'su2_m085_history': (os.path.join(SU2_DIR, 'M085', 'history.csv'), 'text/csv', 'SU2_M085_history.csv'),
    'su2_m085_surface': (os.path.join(SU2_DIR, 'M085', 'surface_flow.csv'), 'text/csv', 'SU2_M085_surface_flow.csv'),
}

@app.get('/api/download/<key>')
@login_required
def download_project_file(key):
    entry = DOWNLOAD_FILES.get(key)
    if not entry:
        return jsonify(error='Unknown file.'), 404
    path, mime, fname = entry
    if not os.path.isfile(path):
        return jsonify(error='Not yet simulated.'), 404
    return send_file(path, mimetype=mime, as_attachment=True, download_name=fname)

@app.get('/api/reference')
@login_required
def reference_data():
    alpha = 2.0
    cp_avail = os.path.isfile(CP_CSV_PATH)
    su2_statuses = {0.8: load_su2_case('M080')['status'], 0.85: load_su2_case('M085')['status']}
    rows = []
    for m in ALL_MACHS:
        v = m * ISA_A
        q = 0.5 * ISA_RHO * v**2
        cl0 = 2.0 * math.pi * math.radians(alpha)
        in_pg = m in PG_MACHS
        pg = (1.0 / math.sqrt(1.0 - m**2)) if in_pg else None
        cl_pg = (cl0 * pg) if in_pg else None
        rows.append({
            'mach': m, 'velocity': v, 'density': ISA_RHO, 'q': q,
            'cp_crit': cp_critical(m),
            'cl0': cl0 if in_pg else None,
            'pg': pg, 'cl_pg': cl_pg,
            'theory_status': 'Theory (PG)' if in_pg else 'requires SU2',
            'warning': f'> Mcr ({M_CR:.2f})' if (in_pg and m > M_CR) else ('Transonic' if not in_pg else ''),
            'xfoil_status': 'CSV loaded' if cp_avail else 'Not yet simulated',
            'su2_status': su2_statuses.get(m, 'N/A (subsonic PG)') if m not in su2_statuses else su2_statuses[m],
        })
    cp_crit_curve = [{'x': round(0.30 + i * 0.02, 2), 'y': cp_critical(0.30 + i * 0.02)} for i in range(31)]
    return jsonify(
        isa={'T': ISA_T, 'p': ISA_P, 'gamma': ISA_GAMMA, 'R': ISA_R, 'rho': ISA_RHO, 'a': ISA_A,
             'alpha': alpha, 'chord': 1.0, 'mcr': M_CR},
        freestream=rows, cp_crit_curve=cp_crit_curve,
    )

@app.get('/api/cases')
@login_required
def list_cases():
    user=current_user()
    with connection() as conn:
        rows=conn.execute('SELECT * FROM cases WHERE user_id=? ORDER BY id DESC LIMIT 100',(user['id'],)).fetchall()
    return jsonify([dict(r) for r in rows])

@app.post('/api/cases')
@login_required
def save_case():
    try: r=calculate(parse_inputs(body()))
    except ValueError as exc: return jsonify(error=str(exc)),400
    user=current_user()
    with connection() as conn:
        cols=['user_id','created_at']+FIELDS
        values=[user['id'],timestamp()]+[r[f] for f in FIELDS]
        cur=conn.execute(f"INSERT INTO cases ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",values)
    return jsonify(id=cur.lastrowid,**r),201

@app.delete('/api/cases/<int:case_id>')
@login_required
def delete_case(case_id):
    user=current_user()
    with connection() as conn:
        result=conn.execute('DELETE FROM cases WHERE id=? AND user_id=?',(case_id,user['id']))
    if not result.rowcount: return jsonify(error='Case not found.'),404
    return jsonify(deleted=case_id)

@app.get('/api/export')
@login_required
def export():
    user=current_user()
    with connection() as conn:
        rows=[dict(r) for r in conn.execute('SELECT * FROM cases WHERE user_id=? ORDER BY id',(user['id'],))]
    stream=io.StringIO()
    cols=['id','created_at']+FIELDS
    writer=csv.DictWriter(stream,fieldnames=cols,extrasaction='ignore')
    writer.writeheader();writer.writerows(rows)
    return send_file(io.BytesIO(stream.getvalue().encode('utf-8-sig')),
                     mimetype='text/csv',as_attachment=True,download_name='my_naca0012_cases.csv')

@app.get('/api/admin/overview')
@admin_required
def admin_overview():
    with connection() as conn:
        users=[dict(r) for r in conn.execute('SELECT id,username,email,role,created_at FROM users ORDER BY id DESC LIMIT 100')]
        count=conn.execute('SELECT COUNT(*) FROM cases').fetchone()[0]
        cases=[dict(r) for r in conn.execute('''SELECT cases.id,cases.created_at,cases.alpha,cases.mach,
                   users.username FROM cases JOIN users ON users.id=cases.user_id ORDER BY cases.id DESC LIMIT 100''')]
    return jsonify(users=users,cases=cases,case_count=count)

@app.delete('/api/admin/cases/<int:case_id>')
@admin_required
def admin_delete(case_id):
    with connection() as conn: result=conn.execute('DELETE FROM cases WHERE id=?',(case_id,))
    if not result.rowcount: return jsonify(error='Case not found.'),404
    return jsonify(deleted=case_id)

setup_database()
if __name__=='__main__': app.run(host='127.0.0.1',port=5000,debug=False)
