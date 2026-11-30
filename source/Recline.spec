# Build-only PyInstaller recipe. Runtime has no dependency on a Python install.
from pathlib import Path

root = Path(SPECPATH)
a = Analysis(
    [str(root / 'menubar.py')],
    pathex=[str(root)],
    datas=[(str(root / 'static'), 'static'),
           (str(root / 'assets' / 'StatusIcon.png'), 'assets'),
           (str(root / 'assets' / 'StatusIcon@2x.png'), 'assets')],
    hiddenimports=['AppKit', 'Foundation', 'Quartz', 'Quartz.CoreImage', 'ApplicationServices'],
    excludes=['tkinter', 'pytest', 'IPython', 'matplotlib', 'numpy', 'PIL'],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='Recline',
          console=False, argv_emulation=False, target_arch=None)
coll = COLLECT(exe, a.binaries, a.datas, name='Recline')
app = BUNDLE(coll, name='Recline.app', icon=str(root / 'assets' / 'Recline.icns'),
             bundle_identifier='local.recline.remote',
             info_plist={
                 'CFBundleDisplayName': 'Recline',
                 'CFBundleShortVersionString': '1.2.0',
                 'CFBundleVersion': '4',
                 'LSUIElement': True,
                 'NSHighResolutionCapable': True,
                 'LSMinimumSystemVersion': '12.0',
                 'NSLocalNetworkUsageDescription': 'Connect your iPhone on local Wi-Fi to control this Mac.',
             })
