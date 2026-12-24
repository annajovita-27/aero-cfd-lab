"""NACA 0012 educational web app with authenticated per-user case storage."""
import csv
import io
import math
import os
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from functools import wraps
from flask import Flask, jsonify, request, send_file, send_from_directory, session
from werkzeug.security import generate_password_hash, check_password_hash

ROOT = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get('DATABASE_PATH', os.path.join(ROOT, 'cases.db'))
app = Flask(__name__, static_folder='static', static_url_path='/static')
app.config.update(SECRET_KEY=os.environ.get('SECRET_KEY') or secrets.token_hex(32),
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                  SESSION_COOKIE_SECURE=os.environ.get('COOKIE_SECURE') == '1',
                  MAX_CONTENT_LENGTH=16 * 1024)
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
        conn.execute('''CREATE TABLE IF NOT EXISTS cases (
             id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
             created_at TEXT NOT NULL,
             alpha REAL, velocity REAL, density REAL, chord REAL, reynolds REAL, mach REAL,
             cl0 REAL, pg REAL, cl REAL, cd REAL, ld REAL, q REAL, lift REAL, drag REAL)''')
        admin_name = os.environ.get('ADMIN_USERNAME','').strip().lower()
        admin_password = os.environ.get('ADMIN_PASSWORD','')
        if admin_name and len(admin_password) >= 12:
            existing_admin = conn.execute("SELECT id FROM users WHERE role='admin' LIMIT 1").fetchone()
            exists = conn.execute('SELECT id FROM users WHERE username=?',(admin_name,)).fetchone()
            if not existing_admin and not exists:
                conn.execute('INSERT INTO users (username,password_hash,role,created_at) VALUES (?,?,?,?)',
                             (admin_name,generate_password_hash(admin_password),'admin',timestamp()))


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


def current_user():
    uid=session.get('uid')
    if not uid: return None
    with connection() as conn:
        row=conn.execute('SELECT id,username,role FROM users WHERE id=?',(uid,)).fetchone()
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


@app.before_request
def check_csrf():
    # CSRF protection for cookie-authenticated JSON mutations.
    if request.method in ('POST','PUT','PATCH','DELETE') and request.path != '/api/analyze':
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
    try:
        data=body()
        username=str(data.get('username','')).strip().lower()
        password=data.get('password','')
        if not re.fullmatch('[a-z0-9_]{3,30}',username):
            raise ValueError('Username: 3-30 lowercase letters, numbers or underscores.')
        if not isinstance(password,str) or not 12 <= len(password) <= 128:
            raise ValueError('Password must be 12-128 characters.')
        with connection() as conn:
            cur=conn.execute('INSERT INTO users (username,password_hash,role,created_at) VALUES (?,?,?,?)',
                             (username,generate_password_hash(password),'user',timestamp()))
            uid=cur.lastrowid
        session.clear();session['uid']=uid;session['csrf']=secrets.token_urlsafe(32)
        return jsonify(user={'id':uid,'username':username,'role':'user'},csrf=session['csrf']),201
    except sqlite3.IntegrityError:
        return jsonify(error='Username is taken.'),409
    except ValueError as exc: return jsonify(error=str(exc)),400

@app.post('/api/login')
def login():
    try: data=body()
    except ValueError as exc: return jsonify(error=str(exc)),400
    username=str(data.get('username','')).strip().lower()
    password=data.get('password','')
    if not isinstance(password,str): return jsonify(error='Invalid credentials.'),401
    with connection() as conn:
        row=conn.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
    if not row or not check_password_hash(row['password_hash'],password):
        return jsonify(error='Invalid credentials.'),401
    session.clear();session['uid']=row['id'];session['csrf']=secrets.token_urlsafe(32)
    return jsonify(user={'id':row['id'],'username':row['username'],'role':row['role']},csrf=session['csrf'])

@app.post('/api/logout')
def logout():
    session.clear()
    return jsonify(ok=True)

@app.post('/api/analyze')
def analyze():
    try:
        p=parse_inputs(body())
        return jsonify(results=calculate(p),curves=curves(p))
    except ValueError as exc: return jsonify(error=str(exc)),400

@app.get('/api/geometry')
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
def cp_data():
    return jsonify(load_cp_csv())

@app.get('/api/reference')
def reference_data():
    alpha = 2.0
    cp_avail = os.path.isfile(CP_CSV_PATH)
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
            'su2_status': 'Not yet simulated',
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
        users=[dict(r) for r in conn.execute('SELECT id,username,role,created_at FROM users ORDER BY id DESC LIMIT 100')]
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
