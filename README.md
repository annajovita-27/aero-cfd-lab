# NACA 0012 Aerodynamic Research Lab

Flask + SQLite web app comparing **Theory** (ISA sea level, thin-airfoil + Prandtl-Glauert), **XFOIL-based PG** (`data/NACA0012_PG_Results.csv`), and **SU2 v8.6.0 Euler** (`data/su2/M080`, `M085`) for NACA 0012 at `α = 2°`, `c = 1 m`, `T = 288.15 K`, `p = 101325 Pa`, `γ = 1.4`, `R = 287`.

## Views
- **Home**, **Theory**, **Calculator**, **Geometry**, **Results**, **Compare**, **About** (with Limitations), **Account**, and **Admin**.
- Anonymous users can browse all data and run analyses. Registered users can save, manage, and export their own comparison cases.

## Local Launch
```bash
python3 -m pip install -r requirements.txt
export ADMIN_USERNAME="your_admin"
export ADMIN_PASSWORD="replace-with-a-12plus-char-password"
export SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
python3 app.py
```
Open `http://127.0.0.1:5000`. Keep credentials private and out of git.

## Production Security & Environment Variables
| Variable | Purpose |
|---|---|
| `APP_ENV=production` | Enables production mode (also auto-detected on PythonAnywhere, Fly.io, Render, Koyeb, Railway). |
| `SECRET_KEY` | **Required in production** (min 32 chars). Generate with `secrets.token_hex(32)`. |
| `DATABASE_PATH` | Optional SQLite path (use a persistent directory/volume, e.g. `/home/<user>/data/cases.db`). |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | Used once on initial DB creation to seed the admin account (`≥ 12` char password). |
| `COOKIE_SECURE` | Defaults to `1` (HTTPS-only cookies) in production and `0` locally. |
| `TRUST_PROXY=1` | Enables `ProxyFix` (auto-enabled in production) for accurate HTTPS detection and client IP rate limiting. |

Protections enabled:
- SQLite-backed rate limiting: `/api/login` (`10` attempts / `5 min` per IP), `/api/register` (`5` attempts / `1 hr` per IP), returning HTTP `429` with `Retry-After`.
- HttpOnly, SameSite=Lax, Secure cookies behind HTTPS.
- CSRF token check on mutating routes (except public `/api/analyze`).
- Security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`).

Production WSGI command (`Procfile`):
```bash
gunicorn -w 2 --timeout 60 -b 0.0.0.0:${PORT:-5000} app:app
```

## Free Hosting Comparison (SQLite Persistence Check)
| Platform | SQLite survives restarts? | Key terms / limits (2026) |
|---|---|---|
| **PythonAnywhere (Beginner, Free)** | **Yes — persistent 512 MiB disk** | No credit card. HTTPS at `username.pythonanywhere.com`. 1 worker. Must click **"Run until 1 month from today"** monthly to keep live. Custom domain is paid. |
| **Fly.io (Personal Free w/ card)** | **Yes (with Volume)** | Requires credit card for `$5/mo` usage credit; volumes `$0.15/GB-mo` (max 5 GB/vol). Auto-bills if credit exceeded. No card = `$1` 7-day trial only. |
| **Render (Free)** | **No** | Ephemeral filesystem (wiped on sleep/restart). Persistent disks are paid (`$0.25/GB-mo`). Free Postgres expires after 30 days. |
| **Koyeb (Free)** | **No** | Ephemeral 2 GB SSD. Volumes cannot be attached to Free/Eco instances. |

**Best truly free option with persistent SQLite (no card): PythonAnywhere Beginner.**

## Step-by-Step Deploy: PythonAnywhere (Free)
1. Create a free Beginner account at https://www.pythonanywhere.com/.
2. Open a **Bash console** and clone your repo:
   ```bash
   git clone https://github.com/annajovita-27/aero-cfd-lab.git
   cd aero-cfd-lab
   python3 --version  # note this version and use the same one for the venv and web app
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   mkdir -p /home/<your-username>/aero-data
   ```
3. Generate secrets and save them in `/home/<your-username>/.env_aero` (not in git):
   ```bash
   python3 -c "import secrets; print(secrets.token_hex(32))"
   ```
   Put in `/home/<your-username>/.env_aero`:
   ```bash
   APP_ENV=production
   SECRET_KEY=<64-hex-chars-from-above>
   DATABASE_PATH=/home/<your-username>/aero-data/cases.db
   ADMIN_USERNAME=<your-admin>
   ADMIN_PASSWORD=<12plus-char-password>
   ```
   Lock permissions: `chmod 600 /home/<your-username>/.env_aero`.
4. Go to **Web → Add a new web app → Manual configuration** and select the same Python version shown by `python3 --version` (matching your venv).
5. Set **Source code** to `/home/<your-username>/aero-cfd-lab` and **Virtualenv** to `/home/<your-username>/aero-cfd-lab/venv`.
6. Click the **WSGI configuration file** link and replace its contents with:
   ```python
   import os, sys
   path = '/home/<your-username>/aero-cfd-lab'
   if path not in sys.path:
       sys.path.insert(0, path)
   with open('/home/<your-username>/.env_aero') as f:
       for line in f:
           line = line.strip()
           if line and not line.startswith('#') and '=' in line:
               k, v = line.split('=', 1)
               os.environ.setdefault(k, v)
   from app import app as application
   ```
7. Under **Security**, enable **Force HTTPS**.
8. Click **Reload** on the **Web** tab and visit `https://<your-username>.pythonanywhere.com`.
9. Verify `/api/su2`, `/api/cp`, login, and saving a case — then **Reload** again and confirm the saved case persists.
10. Once a month, open the **Web** tab and click **Run until 1 month from today** to prevent expiry.

## Alternative: Gunicorn + Volume (Fly.io or VPS)
If running under `gunicorn` (e.g., Fly.io with a mounted `/data` volume or a low-cost VPS):
```bash
export APP_ENV=production
export SECRET_KEY="<64-hex-chars>"
export DATABASE_PATH="/data/cases.db"
export ADMIN_USERNAME="<your-admin>"
export ADMIN_PASSWORD="<12plus-char-password>"
gunicorn -w 2 --timeout 60 -b 0.0.0.0:8000 app:app
```

## Offline SU2 Reproduction
Run `su2/colab_run_su2.py` in Google Colab (SU2 v8.6.0, configs `su2/inv_NACA0012_M080.cfg` and `inv_NACA0012_M085.cfg`) and extract `su2_results_NACA0012.zip` into the repo root (`data/su2/M080`, `data/su2/M085`).

## Scientific Limitations
Velocity, density, and dynamic pressure are derived from Mach at ISA sea level (`T = 288.15 K`, `p = 101325 Pa`, `gamma = 1.4`, `R = 287`). Lift uses thin-airfoil theory with Prandtl-Glauert correction (`CL = 2*pi*alpha/sqrt(1-M^2)`) for `M = 0.30, 0.50, 0.70` only; `M = 0.70` exceeds `Mcr ≈ 0.64`. Calculator drag is **illustrative** only. Both XFOIL-based PG and SU2 Euler are **inviscid only** on a **single mesh**, with **no mesh-independence study** and **no experimental validation**. Not for real engineering or flight decisions.
