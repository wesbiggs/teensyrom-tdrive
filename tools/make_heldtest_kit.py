#!/usr/bin/env python3
"""Build build/heldtest-kit.zip: HELDTEST's PRG, tools/heldtest.py, teensyrom-rcp's trlib.py and its licence, and
tests/heldtest-kit/README.md, for others to run on their own C64 and TeensyROM+ (docs/DESIGN.md 69).
trlib.py comes from $TRLIB_DIR or ../teensyrom-rcp next to this repository; its commit goes into VERSIONS.txt."""
import os, shutil, subprocess, sys, zipfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
rcp = Path(os.environ.get("TRLIB_DIR") or root.parent / "teensyrom-rcp")
prg = root / "build" / "testdisk" / "heldtest.prg"
if not (rcp / "trlib.py").exists():
    sys.exit(f"make_heldtest_kit: no trlib.py in {rcp} (set TRLIB_DIR)")
if not prg.exists():
    sys.exit(f"make_heldtest_kit: {prg} missing (make testdisk)")

def rev(d):
    try:
        r = subprocess.run(["git", "-C", str(d), "describe", "--always", "--dirty"], capture_output=True, text=True, check=True)
        return r.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"

out = root / "build" / "heldtest-kit"
shutil.rmtree(out, ignore_errors=True)
out.mkdir(parents=True)
shutil.copy(prg, out / "heldtest.prg")
shutil.copy(root / "tools" / "heldtest.py", out / "heldtest.py")
shutil.copy(rcp / "trlib.py", out / "trlib.py")
shutil.copy(rcp / "LICENSE", out / "LICENSE-trlib")
shutil.copy(root / "tests" / "heldtest-kit" / "README.md", out / "README.md")
(out / "VERSIONS.txt").write_text(f"teensyrom-tdrive {rev(root)} (github.com/wesbiggs/teensyrom-tdrive: tests/asm/heldtest.s, tools/heldtest.py)\n"
                                  f"teensyrom-rcp    {rev(rcp)} (github.com/wesbiggs/teensyrom-rcp: trlib.py)\n")
z = root / "build" / "heldtest-kit.zip"
with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
    for p in sorted(out.iterdir()):
        info = zipfile.ZipInfo(f"heldtest-kit/{p.name}", (2026, 1, 1, 0, 0, 0))
        info.external_attr = (0o755 if p.suffix == ".py" else 0o644) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        f.writestr(info, p.read_bytes())
print(z)
