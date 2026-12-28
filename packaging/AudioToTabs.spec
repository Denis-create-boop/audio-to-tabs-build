# -*- mode: python ; coding: utf-8 -*-
"""Windows x64, CPU-only portable app. Run from repository root with PyInstaller."""
import sys
import subprocess
from pathlib import Path
from importlib.metadata import distributions
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata

root=Path(SPECPATH).parent.resolve()
if sys.platform!='win32' or sys.maxsize < 2**32:
    raise RuntimeError('Build on 64-bit Windows; PyInstaller cannot cross-compile from Linux.')

# Only the Apache-2.0 Basic Pitch ONNX package model. No TF/TFLite/CoreML model
# data and no Demucs/RoFormer weights. FFmpeg is retrieved directly by owner.
datas=collect_data_files('basic_pitch',includes=['saved_models/icassp_2022/nmp.onnx'])
if len(datas)!=1:
    raise RuntimeError('Exactly one Basic Pitch ONNX model must be present')
for pkg in ('librosa','resampy','lazy_loader','numba','llvmlite','demucs','onnxruntime','soundfile','imageio_ffmpeg'):
    ds=collect_data_files(pkg,excludes=['**/tests/**','**/test/**','**/*.exe','**/*.th','**/*.pt','**/*.ckpt','**/*.pth','**/*.onnx','**/*.tflite','**/*.mlmodel','**/binaries/*'])
    datas+=ds
# imageio checks importlib.resources.path(package,'__init__.py') even with no binary.
datas+=collect_data_files('imageio_ffmpeg',include_py_files=True,includes=['binaries/__init__.py'])
# Preserve metadata (distribution versions, requirements, license texts) for
# dynamic runtime discovery. The isolated build environment contains only pins
# and their dependencies, plus PyInstaller tooling.
for distribution in distributions():
    name=distribution.metadata['Name']
    datas+=copy_metadata(name)
    for entry in distribution.files or ():
        if entry.name.lower().startswith(('license','copying','notice','copyright')):
            path=distribution.locate_file(entry)
            if path.is_file(): datas.append((str(path),'third_party_licenses/'+name+'/'+str(entry.parent).replace('..','_')))
# Give replaceable LGPL guitarpro source as external .py modules, not PYZ.
# Torch and librosa/Numba inspect source code at runtime (JIT / lazy imports).
module_modes={'guitarpro':'py','librosa':'pyz+py','numba':'pyz+py','resampy':'pyz+py','torch':'pyz+py','torchaudio':'pyz+py','demucs':'pyz+py','julius':'pyz+py'}

# Avoid exhaustive TensorFlow/CoreML/training imports. Standard PyInstaller
# hooks still run for Python, Tk, numpy, scipy, sklearn, torch, llvmlite.
def runtime_module(name):
    pieces=name.split('.')
    return not any(p in {'test','tests','testing','benchmark','benchmarks','examples','train','training','data','visualize','evaluate'} for p in pieces)

hidden=['demucs.separate','demucs.pretrained','demucs.api','basic_pitch.inference','basic_pitch.note_creation','onnxruntime.capi.onnxruntime_pybind11_state','soundfile','_soundfile_data','imageio_ffmpeg.binaries','sklearn.utils._cython_blas','scipy.special._ufuncs_cxx','numba.core.runtime._nrt_python','numba.np.ufunc._internal','numba.np.ufunc.workqueue','numba.np.ufunc.omppool','llvmlite.binding','tkinter','tkinter.ttk','tkinter.filedialog','tkinter.messagebox','winsound','unittest.mock']
for pkg in ('librosa','resampy','demucs','guitarpro','numba','lazy_loader','onnxruntime','mido'):
    hidden+=collect_submodules(pkg,filter=runtime_module,on_error='warn once')

binaries=[]
for pkg in ('torch','torchaudio','onnxruntime','llvmlite','_soundfile_data','numpy','scipy','sklearn'):
    binaries+=collect_dynamic_libs(pkg)
a=Analysis([str(root/'packaging'/'portable_entry.py')],pathex=[str(root)],binaries=binaries,datas=datas,hiddenimports=sorted(set(hidden)),
    hookspath=[],hooksconfig={},runtime_hooks=[],excludes=['tensorflow','tensorflow_intel','tf_keras','coremltools','tflite_runtime','tensorboard','torchvision','triton','jupyter','IPython','pytest','matplotlib','gradio','pandas'],
    noarchive=False,module_collection_mode=module_modes)
# A hook could otherwise auto-collect the imageio FFmpeg binary or model weights.
def allowed(item):
    dest=Path(item[0]); low=dest.as_posix().lower();suffix=dest.suffix.lower()
    if suffix in ('.th','.ckpt','.pt','.pth','.safetensors','.tflite','.mlmodel'):return False
    if suffix=='.onnx' and not low.endswith('basic_pitch/saved_models/icassp_2022/nmp.onnx'):return False
    if dest.name.lower().startswith(('ffmpeg','ffprobe')) and (suffix=='.exe' or not suffix):return False
    if 'basic_pitch/saved_models/' in low and not low.endswith('basic_pitch/saved_models/icassp_2022/nmp.onnx'):return False
    return True

a.datas=[entry for entry in a.datas if allowed(entry)]
a.binaries=[entry for entry in a.binaries if allowed(entry)]
# True bootloader splash, visible before the Python GUI starts. The PNG is
# generated only in the build directory (never committed); no fake progress.
splash_image=root/'build'/'generated_assets'/'splash.png'
subprocess.check_call([sys.executable,str(root/'packaging'/'generate_splash.py'),str(splash_image)])
splash=Splash(str(splash_image),binaries=a.binaries,datas=a.datas,
    text_pos=(65,233),text_size=-16,text_font='Segoe UI',text_color='#d7e0e3',
    text_default='Запуск приложения…',always_on_top=True,center='active')
pyz=PYZ(a.pure)
exe=EXE(pyz,splash,a.scripts,[],exclude_binaries=True,name='AudioToTabs',debug=False,bootloader_ignore_signals=False,strip=False,upx=False,console=False,disable_windowed_traceback=False)
coll=COLLECT(exe,splash.binaries,a.binaries,a.datas,strip=False,upx=False,name='AudioToTabs')
