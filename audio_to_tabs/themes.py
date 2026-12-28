"""Approved palettes and a non-sensitive local theme preference."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk

THEMES = {
    '1_rock': {'bg':'#151418','title':'#0e0e10','panel':'#211f25','well':'#18161b','raised':'#2c2932','btn':'#343039','accent':'#e95764','soft':'#602e39','soft2':'#853c48','text':'#f1edf0','muted':'#aaa1ac','hint':'#8d8390','score':'#f6f2ef','ink':'#30282b','grid':'#a2999d'},
    '2_midnight': {'bg':'#111a2c','title':'#0b1325','panel':'#1c2940','well':'#151f35','raised':'#25344f','btn':'#2d405e','accent':'#70a6fa','soft':'#2a4779','soft2':'#335d9d','text':'#edf5ff','muted':'#a1b6d2','hint':'#7b95b6','score':'#f1f5fa','ink':'#24354b','grid':'#9baabb'},
    '3_graphite': {'bg':'#17191b','title':'#0f1011','panel':'#23272a','well':'#191c1e','raised':'#2c3033','btn':'#3b4044','accent':'#d7e0e3','soft':'#394347','soft2':'#505c60','text':'#f4f6f6','muted':'#b0b8bc','hint':'#8c979b','score':'#f1f2f1','ink':'#242729','grid':'#a1a7aa'},
    '4_light': {'bg':'#e8ebf0','title':'#dce2e9','panel':'#f8f9fb','well':'#e9edf4','raised':'#eef1f6','btn':'#dbe3ee','accent':'#356bb0','soft':'#d8e6fa','soft2':'#c6defc','text':'#1d3047','muted':'#354b62','hint':'#546b81','score':'#ffffff','ink':'#1e2c3b','grid':'#adb8c5'},
    '5_forest': {'bg':'#171d17','title':'#101510','panel':'#222c23','well':'#19211a','raised':'#2c392d','btn':'#38473a','accent':'#b1ce86','soft':'#394c31','soft2':'#4c663d','text':'#ecf0e9','muted':'#b1bfac','hint':'#8b9b86','score':'#f0f3e8','ink':'#29382a','grid':'#a2ae99'},
}
THEME_LABELS = {
    '1_rock':'1 · Рок / красный', '2_midnight':'2 · Полуночный синий',
    '3_graphite':'3 · Графит / серебро', '4_light':'4 · Светлая студия',
    '5_forest':'5 · Лесной / оливковый',
}
DEFAULT_THEME='3_graphite'


def config_path():
    root = os.environ.get('LOCALAPPDATA') if os.name == 'nt' else os.environ.get('XDG_CONFIG_HOME')
    return (Path(root) if root else Path.home()/('AppData/Local' if os.name=='nt' else '.config'))/'AudioToTabs'/'settings.json'


def load_theme(path=None):
    try:
        key=json.loads(Path(path or config_path()).read_text(encoding='utf-8')).get('theme')
        return key if key in THEMES else DEFAULT_THEME
    except (OSError,ValueError,TypeError,AttributeError):
        return DEFAULT_THEME


def save_theme(theme,path=None):
    if theme not in THEMES:
        raise ValueError('Неизвестная тема.')
    target=Path(path or config_path())
    target.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=target.parent,delete=False) as handle:
            temporary=Path(handle.name)
            json.dump({'theme':theme},handle)
        os.replace(temporary,target)
    finally:
        if temporary is not None and temporary.exists(): temporary.unlink()


def accent_ink(theme):
    return '#ffffff' if theme=='4_light' else '#14181d'


def rounded_image(master, fill, size=25, radius=10):
    """Nine-slice image, rounded corners without a border or a raster dependency."""
    result=tk.PhotoImage(master=master,width=size,height=size)
    for y in range(size):
        cy=max(radius-.5,min(y,size-radius-.5))
        active=[]
        for x in range(size):
            cx=max(radius-.5,min(x,size-radius-.5))
            if (x-cx)**2+(y-cy)**2 <= radius**2:
                active.append(x)
        if active:
            # One Tcl call for a contiguous span instead of hundreds of pixels.
            result.put(fill,to=(active[0],y,active[-1]+1,y+1))
    return result


class ThemeManager:
    def __init__(self,root):
        self.root=root
        self.style=ttk.Style(root)
        self.style.theme_use('clam')
        self.rounded={}
    
    def apply(self,key):
        p=THEMES[key]; s=self.style
        self.root.configure(background=p['bg'])
        s.configure('.',font=('Segoe UI',10),background=p['panel'],foreground=p['text'],
                    borderwidth=0,relief='flat',focuscolor=p['soft2'],lightcolor=p['panel'],darkcolor=p['panel'])
        s.configure('TFrame',background=p['panel'])
        s.configure('Shell.TFrame',background=p['bg'])
        s.configure('Header.TFrame',background=p['title'])
        s.configure('Footer.TFrame',background=p['bg'])
        s.configure('TLabel',background=p['panel'],foreground=p['text'])
        s.configure('Header.TLabel',background=p['title'],foreground=p['text'])
        s.configure('HeaderHint.TLabel',background=p['title'],foreground=p['muted'])
        s.configure('Footer.TLabel',background=p['bg'],foreground=p['text'])
        s.configure('FooterHint.TLabel',background=p['bg'],foreground=p['muted'])
        s.configure('Hint.TLabel',foreground=p['muted'])
        s.configure('TButton',background=p['btn'],foreground=p['text'],padding=(10,7),borderwidth=0)
        s.map('TButton',background=[('disabled',p['well']),('pressed',p['soft2']),('active',p['raised'])],
              foreground=[('disabled',p['hint'])])
        s.configure('Accent.TButton',background=p['accent'],foreground=accent_ink(key),padding=(10,9))
        s.map('Accent.TButton',background=[('disabled',p['well']),('pressed',p['soft2']),('active',p['accent'])],
              foreground=[('disabled',p['hint']),('pressed',p['text'])])
        for name in ('TEntry','TCombobox','TSpinbox'):
            s.configure(name,fieldbackground=p['well'],background=p['btn'],foreground=p['text'],arrowcolor=p['muted'],
                        insertcolor=p['text'],selectbackground=p['soft2'],selectforeground=p['text'],padding=5)
            s.map(name,fieldbackground=[('disabled',p['panel']),('readonly',p['well'])],
                  foreground=[('disabled',p['hint']),('readonly',p['text'])])
        s.configure('TCheckbutton',background=p['panel'],foreground=p['text'],indicatorbackground=p['well'],indicatorforeground=p['text'])
        s.map('TCheckbutton',background=[('active',p['raised'])],foreground=[('disabled',p['hint'])],
              indicatorbackground=[('selected',p['accent'])],indicatorforeground=[('selected',accent_ink(key))])
        s.configure('Treeview',background=p['well'],fieldbackground=p['well'],foreground=p['text'],rowheight=25,borderwidth=0)
        s.map('Treeview',background=[('selected',p['soft2'])],foreground=[('selected',p['text'])])
        s.configure('Treeview.Heading',background=p['raised'],foreground=p['text'],padding=(5,6))
        s.map('Treeview.Heading',background=[('active',p['btn'])])
        for name in ('Horizontal.TScrollbar','Vertical.TScrollbar'):
            s.configure(name,background=p['btn'],troughcolor=p['well'],arrowcolor=p['muted'],gripcount=0,borderwidth=0)
            s.map(name,background=[('active',p['soft2'])])
        s.configure('Horizontal.TProgressbar',background=p['accent'],troughcolor=p['well'],borderwidth=0)
        s.configure('TPanedwindow',background=p['bg'],sashwidth=7)
        self.root.option_add('*TCombobox*Listbox.background',p['well'])
        self.root.option_add('*TCombobox*Listbox.foreground',p['text'])
        self.root.option_add('*TCombobox*Listbox.selectBackground',p['soft2'])
        self.root.option_add('*TCombobox*Listbox.selectForeground',p['text'])
        # Create elements once per palette; retain image refs for Tk.
        if key not in self.rounded:
            card=rounded_image(self.root,p['panel'])
            element='Card'+key+'.background'
            s.element_create(element,'image',card,border=11,sticky='nsew')
            self.rounded[key]=(card,element)
        s.layout('Card.TFrame',[(self.rounded[key][1],{'sticky':'nsew'})])
        s.configure('Card.TFrame',background=p['panel'],padding=12)
        return p
