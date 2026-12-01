#!/usr/bin/env python3
"""Install the application for the current desktop user."""
import base64
import hashlib
import io
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parent
APP_ID = "io.github.zalimannard.FlashPlayer"
VERSION = "0.8.0"
DIGEST = "zN3i1HFjSrH0VhdUlz0c5Fd2aVqYz4pgQ4UlmmeJ/GdCcIdgIl4uWOdPwG+LoU/4JuuNAnPecjtoLbgiSTRCCw=="
ASSETS = ("ruffle.js", "ruffle_web_bg.QDRSAAAZ.wasm", "ruffle_web-wasm_mvp_bg.UMWKJ7EM.wasm",
          "LICENSE_MIT", "LICENSE_APACHE", "package.json")


def engine():
    dest = ROOT / "engine"
    if all((dest / name).is_file() for name in ASSETS):
        return
    url = f"https://registry.npmjs.org/@ruffle-rs/ruffle/-/ruffle-{VERSION}.tgz"
    with urllib.request.urlopen(url, timeout=90) as response:
        payload = response.read()
    if hashlib.sha512(payload).digest() != base64.b64decode(DIGEST):
        raise ValueError("Unexpected Ruffle archive checksum")
    dest.mkdir(exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        for name in ASSETS:
            data = archive.extractfile("package/" + name).read()
            atomic(dest / name, data)


def atomic(path, data, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
        os.fchmod(out.fileno(), mode)
    os.replace(out.name, path)


def main():
    engine()
    lang = ROOT / "locale/ru/LC_MESSAGES"
    lang.mkdir(parents=True, exist_ok=True)
    subprocess.run(["msgfmt", ROOT / "po/ru.po", "-o", lang / "flash-adwaita.mo"], check=True)
    home = Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
    binary = home / ".local/bin/flash-adwaita"
    command = "#!/bin/sh\nexec " + shlex.join([sys.executable, str(ROOT / "flash_player.py")]) + ' "$@"\n'
    atomic(binary, command.encode(), 0o755)
    desktop = (ROOT / (APP_ID + ".desktop")).read_text()
    path = str(binary).replace("\\", "\\\\").replace('"', '\\"').replace('%','%%').replace('$','\\$').replace(chr(96), '\\'+chr(96))
    desktop = desktop.replace("Exec=flash-adwaita %F", f'Exec="{path}" %F')
    atomic(data / "icons/hicolor/scalable/apps" / (APP_ID + ".svg"), (ROOT / (APP_ID + ".svg")).read_bytes())
    atomic(data / "applications" / (APP_ID + ".desktop"), desktop.encode())
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", data / "applications"], check=True)


if __name__ == "__main__":
    main()
