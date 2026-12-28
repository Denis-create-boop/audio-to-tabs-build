"""Build-time, source-only transparent PNG for PyInstaller's native splash.

Pillow is a build dependency; fonts are taken from the Windows build host. No
external assets, bundled font files, network access, or generated PNG in Git.
"""
from pathlib import Path
import os
import sys
from PIL import Image, ImageDraw, ImageFont

W, H = 620, 280
GRAPHITE = '#23272a'
ACCENT = '#d7e0e3'
TEXT = '#f4f6f6'
MUTED = '#b0b8bc'


def font(size, bold=False):
    win_fonts = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    candidates = [win_fonts / ('segoeuib.ttf' if bold else 'segoeui.ttf'),
                  Path('/usr/share/fonts/truetype/dejavu') / ('DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf')]
    for path in candidates:
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    # Pillow's built-in font does not guarantee Cyrillic. Fail visibly during
    # build rather than delivering an unreadable title / broken glyphs.
    raise RuntimeError('Segoe UI or DejaVu Sans font was not found on build host')


def generate(path):
    image = Image.new('RGBA', (W, H), (0,0,0,0))
    d = ImageDraw.Draw(image)
    # Hard-edged alpha is intentional: PyInstaller's Windows native Tk splash
    # supports only fully transparent or fully opaque regions.
    d.rounded_rectangle((1,1,W-2,H-2), radius=25, fill='#17191b', outline='#505c60', width=1)
    d.rounded_rectangle((28,31,116,119), radius=20, fill=GRAPHITE, outline='#394347', width=1)
    # A custom fretboard/wave emblem, not a copied brand or a music passage.
    for y in (54,63,72,81,90):
        d.line((44,y,100,y), fill='#505c60', width=1)
    for x in (53,69,85):
        d.line((x,49,x,95), fill='#505c60', width=1)
    d.line([(44,81),(53,72),(62,86),(70,56),(79,91),(87,65),(100,72)], fill=ACCENT, width=3, joint='curve')
    d.text((140,35),'Audio to Tabs',font=font(39,True),fill=TEXT,stroke_width=0)
    d.text((142,91),'ГИТАРА  /  БАС',font=font(15,True),fill=MUTED)
    d.line((31,139,W-32,139),fill='#394347',width=1)
    d.text((33,157),'Локальное распознавание табулатур',font=font(20),fill=TEXT)
    # Native runtime status baseline is set by the Splash target at y=230.
    # The full horizontal strip remains empty to avoid overlapping updates.
    d.rounded_rectangle((29,200,W-30,254),radius=13,fill=GRAPHITE)
    d.ellipse((45,222,53,230),fill=ACCENT)
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    image.save(path,'PNG',optimize=True)
    return path


if __name__=='__main__':
    if len(sys.argv)!=2: raise SystemExit('usage: generate_splash.py PATH.png')
    generate(sys.argv[1])
