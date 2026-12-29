from pathlib import Path
import ssl

from PIL import Image, ImageDraw
from PyInstaller.utils.hooks import collect_data_files, collect_submodules


desktop = Path(SPECPATH)
project = desktop.parent
# The bundled Python loads its distrust list alongside ssl.py.
rejected_cas = Path(ssl.__file__).with_name("codex-rejected-cas.pem")
tls_data = [(str(rejected_cas), ".")] if rejected_cas.is_file() else []
icon = desktop / ".build" / "archive.ico"
icon.parent.mkdir(parents=True, exist_ok=True)
cover = Image.new("RGBA", (256, 256))
draw = ImageDraw.Draw(cover)
draw.rounded_rectangle((12, 12, 244, 244), radius=52, fill="#1d251f", outline="#806642", width=8)
draw.ellipse((57, 57, 199, 199), outline="#c8a46d", width=8)
draw.polygon(((128, 42), (151, 103), (213, 128), (151, 153), (128, 214), (105, 153),
              (43, 128), (105, 103)), fill="#c8a46d")
draw.ellipse((114, 114, 142, 142), fill="#1d251f")
cover.save(icon, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (128, 128), (256, 256)])

app = Analysis(
    [str(desktop / "main.py")],
    pathex=[str(project)],
    binaries=[],
    datas=[
        (str(project / "connector"), "connector"),
        (str(project / "frontend" / "dist"), "frontend/dist"),
        *tls_data,
        *collect_data_files("webview"),
    ],
    hiddenimports=collect_submodules("uvicorn"),
    excludes=["PyQt5", "PyQt6", "PySide2", "PySide6", "tkinter", "cefpython3", "gi", "numpy"],
)
package = PYZ(app.pure)
program = EXE(
    package,
    app.scripts,
    [],
    exclude_binaries=True,
    name="PaoPaoArchive",
    console=False,
    icon=str(icon),
    upx=False,
)
distribution = COLLECT(
    program,
    app.binaries,
    app.datas,
    upx=False,
    name="PaoPaoArchive",
)

