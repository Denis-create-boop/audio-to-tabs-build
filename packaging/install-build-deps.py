"""Build runner only. Keep the end-user portable package independent of pip."""
from pathlib import Path
from importlib.metadata import version
import subprocess,sys

if sys.platform!='win32' or sys.maxsize<2**32 or sys.version_info[:2]!=(3,12):
    raise SystemExit('Use Windows x64 CPython 3.12 for the native build')

def pip(*args):
    subprocess.check_call([sys.executable,'-m','pip',*args])

# Install official CPU wheels before resolving the rest of the requirements.
pip('install','--index-url','https://download.pytorch.org/whl/cpu','torch==2.5.1','torchaudio==2.5.1')
req=[]
for line in Path('requirements.txt').read_text(encoding='utf-8').splitlines():
    line=line.strip()
    if line and not line.startswith('#') and not line.lower().startswith('basic-pitch=='):
        req.append(line)
pip('install',*req,'typing-extensions>=4.8','pyinstaller==6.22.3','pyinstaller-hooks-contrib==2026.11','Pillow==13.0.0')
# Basic Pitch metadata selects TensorFlow on Python>=3.11/non-Darwin. The app
# intentionally uses its bundled ONNX only; all inference deps are in pins.
pip('install','--no-deps','basic-pitch==0.4.0')
check=subprocess.run([sys.executable,'-m','pip','check'],capture_output=True,text=True)
print(check.stdout+check.stderr)
if check.returncode and any('basic-pitch 0.4.0 requires tensorflow, which is not installed' not in row.lower().rstrip('.') for row in (check.stdout+check.stderr).splitlines() if row.strip()):
    raise SystemExit('Unexpected dependency conflicts')
# pip may return failure on the intentionally omitted TF requirement only.
if version('torch')!='2.5.1+cpu' or version('torchaudio')!='2.5.1+cpu':
    raise SystemExit('Non-CPU torch wheel found')
from basic_pitch import FilenameSuffix,build_icassp_2022_model_path
assert Path(build_icassp_2022_model_path(FilenameSuffix.onnx)).is_file()
print(sys.version,'build dependencies ready')
