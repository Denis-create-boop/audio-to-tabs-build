Audio to Tabs, Windows 10/11 x64 personal build

SETUP EXE
- Run AudioToTabs-Setup-Windows-x64.exe and choose an installation folder.
  Default: %LOCALAPPDATA%\Programs\AudioToTabs. No administrator rights needed
  for the default location. Optionally select the desktop shortcut and/or launch.
- Launch the program from the Start menu ("Audio to Tabs"), its optional desktop
  shortcut, or AudioToTabs.exe in the chosen folder.
- To uninstall: Windows Settings > Apps > Installed apps > Audio to Tabs.
  Uninstall removes program files and installer-created shortcuts. It asks
  separately if you want to delete the downloaded FFmpeg/Demucs components;
  the default is No. Your own audio files, saved GP5s and settings are preserved.

PORTABLE ZIP (alternative, no setup)
- Extract the entire archive. Keep AudioToTabs.exe and _internal together.
  Run AudioToTabs.exe directly; to remove this portable copy, delete its extracted
  folder after moving any files you saved there. It is not registered in Apps.

FIRST RUN (both editions)
1. A native startup splash appears while the interface loads and closes when the
   main window is ready. Python, pip, and additional runtime installation are
   not required. CLI callers can suppress the startup splash by setting
   PYINSTALLER_SUPPRESS_SPLASH_SCREEN=1 before launching the EXE.
2. The app checks whether its tools/models are ready and offers first-run
   preparation. FFmpeg is retrieved directly from its official package provider;
   for mixed songs, the official Demucs checkpoint is prepared separately.
   Local personal research use only; no model redistribution. The downloaded
   files are reused offline. Isolated tracks do not require Demucs.
3. Choose a local audio file you own or are authorized to process, instrument and
   tuning. Transcription is approximate; verify notation in Guitar Pro 5.

No songs, user accounts, calibration data, or model weights other than the Apache
Basic Pitch ONNX package are included in these builds. There are no paid services.
The executables are unsigned; Windows may ask if you trust this specific file.
See THIRD_PARTY for package licenses and exact build dependency versions.
