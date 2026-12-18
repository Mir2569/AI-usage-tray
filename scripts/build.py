"""同じ一時ビルドから ZIP と Inno Setup を生成する。"""
import argparse
import ast
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"


def build(portable_only):
    if sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32 or sys.prefix == sys.base_prefix:
        raise SystemExit("Python 3.12 x64 の仮想環境でビルドしてください")
    compiler = shutil.which("ISCC.exe")
    if not portable_only and not compiler:
        raise SystemExit("Inno Setup 6 の ISCC.exe を PATH に追加してください。ZIPのみは --portable-only")
    tree = ast.parse((ROOT / "ai_usage_tray/__init__.py").read_text(encoding="utf-8"))
    version = next(ast.literal_eval(n.value) for n in tree.body
                   if isinstance(n, ast.Assign) and n.targets[0].id == "__version__")
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIST) as tmp:
        out = Path(tmp)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onedir", "--noconsole", "--clean",
            "--name", "AIUsageTray", "--icon", str(ROOT / "app.ico"), "--hidden-import", "pystray._win32",
            "--collect-submodules", "ai_usage_tray", "--distpath", tmp,
            "--workpath", str(out / "work"), "--specpath", str(ROOT / "build"),
            str(ROOT / "ai_usage_tray.py"),
        ], cwd=ROOT, check=True)
        folder = out / "AIUsageTray"
        for name in ("app.ico", "LICENSE"):
            shutil.copy2(ROOT / name, folder)
        archive = out / f"AIUsageTray-v{version}-windows-x64.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for path in sorted(folder.rglob("*")):
                if path.name.lower() == "config.json":
                    raise ValueError("個人設定を検出したため配布を中止しました")
                if path.is_file():
                    z.write(path, path.relative_to(out))
        files = [archive]
        if not portable_only:
            subprocess.run([compiler, "/Q", f"/DAppVersion={version}", f"/DPayload={folder}",
                            f"/O{out}", str(ROOT / "scripts/setup.iss")], check=True)
            files.append(out / "AIUsageTray-Setup.exe")
        sums = out / "SHA256SUMS.txt"
        sums.write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                                for p in files), encoding="ascii")
        for p in files + [sums]:
            print(p.replace(DIST / p.name))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--portable-only", action="store_true")
    build(parser.parse_args().portable_only)
