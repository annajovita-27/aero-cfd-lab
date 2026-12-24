"""Self-contained Google Colab script: SU2 v8.6.0 NACA 0012 Euler (M=0.80, M=0.85).

Usage in a Colab cell:
    !python colab_run_su2.py
Produces su2_results_NACA0012.zip structured for data/su2/M080 and data/su2/M085.
"""
import json
import os
import re
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

WORK = Path('/content/su2_naca0012') if Path('/content').exists() else Path.cwd() / 'su2_naca0012'
SU2_TAG = 'v8.6.0'
SU2_DIR = WORK / 'SU2_bin'
MESH_URLS = [
    f'https://raw.githubusercontent.com/su2code/SU2/{SU2_TAG}/QuickStart/mesh_NACA0012_inv.su2',
    'https://raw.githubusercontent.com/su2code/SU2/master/QuickStart/mesh_NACA0012_inv.su2',
]
CASES = [('M080', 0.80), ('M085', 0.85)]

CFG_TEMPLATE = """% SU2 v8.6.0 Euler config — NACA 0012, Mach {mach:.2f}, alpha = 2 deg (ISA sea level)
SOLVER= EULER
MATH_PROBLEM= DIRECT
MACH_NUMBER= {mach:.2f}
AOA= 2.0
SIDESLIP_ANGLE= 0.0
FREESTREAM_TEMPERATURE= 288.15
FREESTREAM_PRESSURE= 101325.0
GAMMA_VALUE= 1.4
GAS_CONSTANT= 287.0
REF_ORIGIN_MOMENT_X= 0.25
REF_ORIGIN_MOMENT_Y= 0.00
REF_ORIGIN_MOMENT_Z= 0.00
REF_LENGTH= 1.0
REF_AREA= 1.0
MESH_FILENAME= mesh_NACA0012_inv.su2
MESH_FORMAT= SU2
MARKER_EULER= ( {euler_marker} )
MARKER_FAR= ( {far_marker} )
MARKER_PLOTTING= ( {euler_marker} )
MARKER_MONITORING= ( {euler_marker} )
NUM_METHOD_GRAD= GREEN_GAUSS
CFL_NUMBER= 10.0
CFL_ADAPT= YES
CFL_ADAPT_PARAM= ( 0.1, 2.0, 10.0, 1e10 )
ITER= 5000
CONV_NUM_METHOD_FLOW= JST
JST_SENSOR_COEFF= ( 0.5, 0.02 )
TIME_DISCRE_FLOW= EULER_IMPLICIT
LINEAR_SOLVER= FGMRES
LINEAR_SOLVER_PREC= ILU
LINEAR_SOLVER_ERROR= 1E-6
LINEAR_SOLVER_ITER= 10
CONV_FIELD= RMS_DENSITY
CONV_RESIDUAL_MINVAL= -8
CONV_STARTITER= 10
CONV_CAUCHY_ELEMS= 100
CONV_CAUCHY_EPS= 1E-6
TABULAR_FORMAT= CSV
OUTPUT_FILES= ( RESTART, PARAVIEW, SURFACE_CSV )
HISTORY_OUTPUT= ( ITER, RMS_RES, AERO_COEFF )
CONV_FILENAME= history
VOLUME_FILENAME= flow
SURFACE_FILENAME= surface_flow
RESTART_FILENAME= restart_flow.dat
OUTPUT_WRT_FREQ= 250
SCREEN_OUTPUT= ( INNER_ITER, RMS_DENSITY, RMS_ENERGY, LIFT, DRAG )
SCREEN_WRT_FREQ_INNER= 50
"""


def run(cmd, cwd=None, env=None):
    print(f'$ {" ".join(cmd)}')
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def install_python_deps():
    run(['python3', '-m', 'pip', 'install', '-q', 'numpy', 'matplotlib', 'vtk'])


def install_su2():
    existing = shutil.which('SU2_CFD')
    if existing:
        print(f'Using existing SU2_CFD: {existing}')
        return existing
    SU2_DIR.mkdir(parents=True, exist_ok=True)
    api_url = f'https://api.github.com/repos/su2code/SU2/releases/tags/{SU2_TAG}'
    req = urllib.request.Request(api_url, headers={'User-Agent': 'colab-su2-naca0012'})
    with urllib.request.urlopen(req) as resp:
        release = json.loads(resp.read().decode())
    assets = [a for a in release.get('assets', []) if 'linux64' in a['name'].lower() and a['name'].endswith('.zip')]
    if not assets:
        raise RuntimeError(f'No linux64 .zip asset found in SU2 release {SU2_TAG}.')
    # Prefer non-mpi single-node binary for Colab.
    asset = next((a for a in assets if 'mpi' not in a['name'].lower()), assets[0])
    zip_path = SU2_DIR / asset['name']
    print(f'Downloading {asset["browser_download_url"]} ...')
    urllib.request.urlretrieve(asset['browser_download_url'], zip_path)
    with zipfile.ZipFile(zip_path, 'r') as zf:
        zf.extractall(SU2_DIR)
    matches = list(SU2_DIR.rglob('SU2_CFD'))
    if not matches:
        raise RuntimeError('SU2_CFD binary not found after extracting archive.')
    su2_cfd = matches[0]
    os.chmod(su2_cfd, 0o755)
    return str(su2_cfd)


def download_and_check_mesh(dest: Path):
    for url in MESH_URLS:
        try:
            print(f'Downloading mesh from {url} ...')
            urllib.request.urlretrieve(url, dest)
            break
        except Exception as exc:
            print(f'  failed: {exc}')
    else:
        raise RuntimeError('Could not download mesh_NACA0012_inv.su2.')
    tags = []
    with open(dest, 'r', encoding='utf-8', errors='ignore') as f:
        for line in f:
            m = re.match(r'\s*MARKER_TAG\s*=\s*(.+)', line)
            if m:
                tags.append(m.group(1).strip())
    print(f'Detected mesh MARKER_TAGs: {tags}')
    euler = next((t for t in tags if 'airfoil' in t.lower()), None)
    far = next((t for t in tags if 'far' in t.lower()), None)
    if not euler or not far:
        raise RuntimeError(f'Expected airfoil and farfield markers; found: {tags}')
    return euler, far


def plot_contours(vtu_path: Path, out_dir: Path, mach: float):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.tri as mtri
    import numpy as np
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy

    reader = vtk.vtkXMLUnstructuredGridReader()
    reader.SetFileName(str(vtu_path))
    reader.Update()
    grid = reader.GetOutput()
    pts = vtk_to_numpy(grid.GetPoints().GetData())[:, :2]
    tris = []
    for i in range(grid.GetNumberOfCells()):
        cell = grid.GetCell(i)
        n = cell.GetNumberOfPoints()
        ids = [cell.GetPointId(j) for j in range(n)]
        if n == 3:
            tris.append(ids)
        elif n == 4:
            tris.append([ids[0], ids[1], ids[2]])
            tris.append([ids[0], ids[2], ids[3]])
    if not tris:
        raise RuntimeError(f'No 2D triangle/quad cells in {vtu_path}.')
    tri = mtri.Triangulation(pts[:, 0], pts[:, 1], np.asarray(tris, dtype=int))
    pd = grid.GetPointData()
    names = [pd.GetArrayName(i) for i in range(pd.GetNumberOfArrays()) if pd.GetArrayName(i)]
    keys = {k.lower(): k for k in names}
    print(f'VTU point_data fields: {names}')

    def pick(*cands):
        for n in cands:
            if n in keys:
                return np.asarray(vtk_to_numpy(pd.GetArray(keys[n])), dtype=float)
        raise KeyError(f'Missing field among {cands}; available: {names}')

    pressure = pick('pressure')
    momentum = pick('momentum')
    density = pick('density')
    if momentum.ndim == 2:
        vel_mag = np.linalg.norm(momentum[:, :2], axis=1) / np.maximum(density, 1e-12)
    else:
        raise RuntimeError('Momentum vector field not found for velocity magnitude.')
    if 'mach' in keys:
        mach_field = pick('mach')
    else:
        a = np.sqrt(1.4 * pressure / np.maximum(density, 1e-12))
        mach_field = vel_mag / np.maximum(a, 1e-12)

    fields = [
        ('mach_contour.png', mach_field, f'Mach Number — NACA 0012 (M={mach:.2f}, α=2°)', 'Mach'),
        ('pressure_contour.png', pressure, f'Static Pressure (Pa) — NACA 0012 (M={mach:.2f}, α=2°)', 'Pressure (Pa)'),
        ('velocity_contour.png', vel_mag, f'Velocity Magnitude (m/s) — NACA 0012 (M={mach:.2f}, α=2°)', '|V| (m/s)'),
    ]
    for fname, values, title, label in fields:
        fig, ax = plt.subplots(figsize=(8, 4.5), dpi=150)
        cf = ax.tricontourf(tri, values, levels=40, cmap='viridis')
        fig.colorbar(cf, ax=ax, label=label)
        ax.set_xlim(-0.5, 1.5)
        ax.set_ylim(-0.75, 0.75)
        ax.set_aspect('equal')
        ax.set_xlabel('x / c')
        ax.set_ylabel('y / c')
        ax.set_title(title)
        fig.tight_layout()
        fig.savefig(out_dir / fname)
        plt.close(fig)


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    install_python_deps()
    su2_cfd = install_su2()
    mesh_file = WORK / 'mesh_NACA0012_inv.su2'
    euler_marker, far_marker = download_and_check_mesh(mesh_file)
    env = os.environ.copy()
    env['SU2_RUN'] = str(Path(su2_cfd).parent)
    env['PATH'] = f"{env['SU2_RUN']}:{env.get('PATH', '')}"

    stage = WORK / 'export'
    if stage.exists():
        shutil.rmtree(stage)
    zip_out = WORK.parent / 'su2_results_NACA0012.zip'

    for label, mach in CASES:
        case_dir = WORK / label
        case_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mesh_file, case_dir / 'mesh_NACA0012_inv.su2')
        cfg_name = f'inv_NACA0012_{label}.cfg'
        (case_dir / cfg_name).write_text(
            CFG_TEMPLATE.format(mach=mach, euler_marker=euler_marker, far_marker=far_marker),
            encoding='utf-8',
        )
        run([su2_cfd, cfg_name], cwd=case_dir, env=env)
        vtu = case_dir / 'flow.vtu'
        if vtu.is_file():
            plot_contours(vtu, case_dir, mach)
        dst = stage / 'data' / 'su2' / label
        dst.mkdir(parents=True, exist_ok=True)
        for fname in (cfg_name, 'history.csv', 'surface_flow.csv', 'flow.vtu',
                      'mach_contour.png', 'pressure_contour.png', 'velocity_contour.png'):
            src = case_dir / fname
            if src.is_file():
                shutil.copy2(src, dst / fname)

    with zipfile.ZipFile(zip_out, 'w', zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(stage.rglob('*')):
            if path.is_file():
                zf.write(path, path.relative_to(stage))
    print(f'Created archive: {zip_out}')
    try:
        from google.colab import files
        files.download(str(zip_out))
    except Exception:
        pass


if __name__ == '__main__':
    main()
