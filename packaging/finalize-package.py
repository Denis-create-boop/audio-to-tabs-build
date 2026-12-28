"""Assemble a private/personal release ZIP and record exact included dependencies."""
from pathlib import Path
from importlib.metadata import distributions
import hashlib,shutil,sys,json,subprocess,re
root=Path('dist/AudioToTabs').resolve()
if not (root/'AudioToTabs.exe').is_file(): raise SystemExit('Missing native executable')
files=[p for p in root.rglob('*') if p.is_file()]
for p in files:
    if p.suffix.lower() in {'.th','.ckpt','.pt','.pth','.safetensors','.tflite','.mlmodel'} or (p.suffix.lower()=='.exe' and p.name.lower().startswith(('ffmpeg','ffprobe'))):
        raise SystemExit(f'Forbidden bundled file: {p.relative_to(root)}')
    if p.suffix.lower()=='.onnx' and not str(p).replace('\\','/').endswith('basic_pitch/saved_models/icassp_2022/nmp.onnx'):
        raise SystemExit(f'Unexpected model: {p.relative_to(root)}')
if not (root/'_internal'/'basic_pitch'/'saved_models'/'icassp_2022'/'nmp.onnx').is_file():raise SystemExit('Missing ONNX package model')
if not (root/'_internal'/'guitarpro'/'__init__.py').is_file():raise SystemExit('Expected externally replaceable LGPL guitarpro source')
# Collect exact interpreter copyright and package versions; dependency license
# records from PyInstaller spec are under _internal/third_party_licenses.
license_dir=root/'THIRD_PARTY';license_dir.mkdir(exist_ok=True)
python_license=Path(sys.base_prefix)/'LICENSE.txt'
if not python_license.is_file():raise SystemExit('Python interpreter license not found')
shutil.copy2(python_license,license_dir/'Python-LICENSE.txt')
manifest={d.metadata['Name']:d.version for d in distributions()}
(license_dir/'build-dependencies.json').write_text(json.dumps(manifest,indent=2,sort_keys=True),encoding='utf-8')
(license_dir/'build-info.txt').write_text(sys.version+'\nGit commit: '+subprocess.check_output(['git','rev-parse','HEAD'],text=True),encoding='utf-8')
shutil.copy2('packaging/PORTABLE-README.txt',root/'READ ME.txt')
shutil.copy2('packaging/THIRD-PARTY-NOTICES.txt',license_dir/'README.txt')
# Source of LGPL PyGuitarPro is collected as editable .py by spec (not PYZ).
# Preserve original package licenses and notices, and exact native LGPL DLL
# sources/provenance where the wheel provides them. No FFmpeg binary/model weights.
archive=Path('AudioToTabs-Windows-x64.zip').resolve()
shutil.make_archive(str(archive.with_suffix('')),'zip',root.parent,root.name)
if archive.stat().st_size>1_900_000_000:raise SystemExit('Archive exceeds safe GitHub release asset size')
h=hashlib.sha256()
with archive.open('rb') as f:
    for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
Path(str(archive)+'.sha256').write_text(h.hexdigest()+'  '+archive.name+'\n',encoding='utf-8')
print(archive.name,archive.stat().st_size,h.hexdigest())
