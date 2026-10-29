"""由 VERSION.txt 生成 PyInstaller 的 --version-file。用法：python tools/gen_version_info.py 输出路径"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TEMPLATE = """# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({tuple}),
    prodvers=({tuple}),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          u'040904B0',
          [
            StringStruct(u'FileDescription', u'RithmPulse'),
            StringStruct(u'FileVersion', u'{version}'),
            StringStruct(u'InternalName', u'RithmPulse'),
            StringStruct(u'OriginalFilename', u'RithmPulse-{version}.exe'),
            StringStruct(u'ProductName', u'RithmPulse'),
            StringStruct(u'ProductVersion', u'{version}'),
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct(u'Translation', [1033, 1200])])
  ]
)
"""


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    version = (ROOT / "VERSION.txt").read_text(encoding="utf-8").strip()
    parts = version.split(".")
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        print(f"VERSION.txt 必须是 a.b.c.d：{version!r}")
        return 1
    out = Path(argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(TEMPLATE.format(tuple=", ".join(parts), version=version), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
