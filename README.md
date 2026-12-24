# NACA 0012 Aerodynamic Research Lab | Login + Administrator Edition

A runnable **local prototype** of a public-analysis, account-based saving web app. It does **not** solve Navier-Stokes equations or produce real CFD data.

## Included
- Frontend: `static/index.html`, `static/style.css`, `static/script.js`
- Backend: `app.py` (Flask + SQLite)
- Roles: anonymous visitors can access `/api/analyze`; registered users can store and export *their own* cases; admin can browse accounts and all recent cases and remove cases.
- The admin role is established **only on first database creation** from the `ADMIN_USERNAME` and `ADMIN_PASSWORD` environment variables. Public registration creates ordinary users only.

## Local launch
1. Install Python 3.10 or newer.
2. Extract ZIP, open a terminal **inside** `naca0012_fullstack`.
3. Set an admin username and private password (at least 12 characters) **before the first start**:
   - **Windows PowerShell**:
     ```powershell
     $env:ADMIN_USERNAME="joe_admin"
     $env:ADMIN_PASSWORD="replace-with-your-own-long-secret-password"
     $env:SECRET_KEY="replace-with-a-long-random-secret-key"
     ```
   - **macOS/Linux**:
     ```bash
     export ADMIN_USERNAME="joe_admin"
     export ADMIN_PASSWORD="replace-with-your-own-long-secret-password"
     export SECRET_KEY="replace-with-a-long-random-secret-key"
     ```
   Keep these credentials completely private. Use unique random secrets. Avoid checking credentials into source control.
4. Install Python dependencies:
   ```bash
   python -m pip install -r requirements.txt
   ```
5. Start the web app:
   ```bash
   python app.py
   ```
6. Open `http://127.0.0.1:5000` in your browser. Click **Account** and sign in with the admin credentials above.

Do **not** double-click `index.html`; it requires the running Flask API. Chart.js uses a CDN for graph rendering and needs an internet connection.

## Public deployment is NOT ready yet
Before publishing, add login rate-limiting and abuse protection, email verification/password recovery, monitoring/backups, durable database storage, HTTPS, production WSGI hosting, and an appropriate privacy policy. Set `COOKIE_SECURE=1` **only behind HTTPS**. Set a stable, strong `SECRET_KEY` on the server. Do not expose Flask's built-in development server directly. Prefer a managed SQL database or properly mounted persistent storage (otherwise local SQLite files may be lost on some hosts). Domain `www.aerocfdlab.com` is only a proposed name; this project does not register or connect it.

## Routes
- `GET /api/session`: logged-in identity and anti-CSRF token
- `POST /api/register`: new normal user
- `POST /api/login`, `POST /api/logout`: sign-in/out
- `POST /api/analyze`: open to everyone
- `GET/POST /api/cases`, `DELETE /api/cases/<id>`: authenticated and scoped to current user
- `GET /api/export`: CSV for current user only
- `GET /api/admin/overview`, `DELETE /api/admin/cases/<id>`: admin only

## Scientific limitations
Velocity, density, and dynamic pressure are derived from Mach at ISA sea level (`T = 288.15 K`, `p = 101325 Pa`, `gamma = 1.4`, `R = 287`). Lift uses thin-airfoil theory with Prandtl-Glauert compressibility correction (`CL = 2*pi*alpha/sqrt(1-M^2)`) for `M = 0.30, 0.50, 0.70` only; `M = 0.70` exceeds `Mcr ≈ 0.64`. Drag uses an **illustrative** curve only, not a project result. Cp reads XFOIL inviscid and Prandtl-Glauert data from `data/NACA0012_PG_Results.csv` when provided (otherwise displays "Not yet simulated"). Transonic cases (`M = 0.80, 0.85`) have no linear theory CL/CD and are **SU2 pending**. Not for real engineering or flight decisions.
