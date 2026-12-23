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
    for name in ('alpha','velocity','density','chord','reynolds','mach'):
        if name not in data or isinstance(data[name],bool):
            raise ValueError(f'Missing or invalid {name}.')
        try: p[name] = float(data[name])
        except (ValueError,TypeError,OverflowError): raise ValueError(f'{name} must be numeric.')
        if not math.isfinite(p[name]): raise ValueError(f'{name} must be finite.')
    if not -10 <= p['alpha'] <= 10: raise ValueError('Angle must be -10 to 10 degrees.')
    for name, hi in [('velocity',1000),('density',10),('chord',100)]:
        if not 0 < p[name] <= hi: raise ValueError(f'{name} must be > 0 and <= {hi}.')
    if not 1000 <= p['reynolds'] <= 1e9: raise ValueError('Reynolds must be 1000 to 1 billion.')
    if p['mach'] not in (.3,.5,.7): raise ValueError('Mach must be 0.3, 0.5 or 0.7.')
    return p


def calculate(p,mach=None):
    mach = p['mach'] if mach is None else mach
    re_factor=max(.80,min(1.,.92+.025*math.log10(p['reynolds']/1e6)))
    cl0=2*math.pi*math.radians(p['alpha'])*re_factor
    pg=1/math.sqrt(1-mach**2)
    cl=cl0*pg
    cd=.008+.004*math.sqrt(1e6/p['reynolds'])+.012*cl**2
    q=.5*p['density']*p['velocity']**2
    return {**p,'mach':mach,'cl0':cl0,'pg':pg,'cl':cl,'cd':cd,'ld':cl/cd,
            'q':q,'lift':q*p['chord']*cl,'drag':q*p['chord']*cd}


def curves(p):
    angles=[-10+i*.5 for i in range(41)]
    outputs=[calculate({**p,'alpha':a}) for a in angles]
    xs=[i/40 for i in range(41)]
    inc=max(-1.5,min(1.5,calculate(p)['cl']))
    base=lambda x: .25-.6*math.sin(math.pi*x)
    response=lambda x:1.25*math.sqrt(max(0,1-x))
    machs=[0,.3,.5,.7]
    return {'angles':angles,'cls':[r['cl'] for r in outputs],
            'cds':[r['cd'] for r in outputs],'x_over_c':xs,
            'cp_upper':[base(x)-inc*response(x) for x in xs],
            'cp_lower':[base(x)+inc*response(x) for x in xs],
            'machs':machs,'mach_cl0':[calculate(p)['cl0']]*len(machs),
            'mach_cl':[calculate(p,m)['cl'] for m in machs]}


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
