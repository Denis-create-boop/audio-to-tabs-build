Audio to Tabs, Windows 10/11 x64 portable personal build

1. Extract the entire archive. Keep AudioToTabs.exe and _internal together.
2. Double click AudioToTabs.exe. A native startup splash appears immediately
   while the interface loads and closes when the main window is ready. Python,
   pip, and system installation are not required.
   CLI callers can suppress the startup splash by setting
   PYINSTALLER_SUPPRESS_SPLASH_SCREEN=1 before launching the EXE.
3. For first use select Prepare Tools in the app (or start AudioToTabs.exe prepare-tools).
   This explicitly downloads FFmpeg from its official package provider to app cache.
4. For mixed songs separately prepare the official Demucs checkpoint. Local personal
   research use only; no model redistribution. The files are downloaded directly and
   then reused offline. Isolated tracks do not require Demucs.
5. Choose a local audio file you own or are authorized to process, instrument and
   tuning. Transcription is approximate; verify notation in Guitar Pro 5.

No songs, user accounts, calibration data, or model weights other than the Apache
Basic Pitch ONNX package are included in this archive. There are no paid services.
The executable is unsigned; Windows may ask if you trust this specific file.
See THIRD_PARTY for package licenses and exact build dependency versions.
