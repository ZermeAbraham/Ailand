"""Verifica o sincroniza la versión de Ailand desde app/version.py sin alterar IDs ni rutas."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read_source_version(root: Path) -> tuple[str, tuple[int, int, int, int]]:
    ver_file = root / "app" / "version.py"
    src = ver_file.read_text(encoding="utf-8")
    m_str = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', src, re.MULTILINE)
    if not m_str:
        raise ValueError(f"No se encontró APP_VERSION en {ver_file}")
    ver = m_str.group(1).strip()
    parts = [int(x) for x in re.findall(r"\d+", ver)[:4]]
    while len(parts) < 4:
        parts.append(0)
    tup = (parts[0], parts[1], parts[2], parts[3])
    m_tup = re.search(
        r"^APP_VERSION_TUPLE\s*(?::[^=]+)?=\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)",
        src,
        re.MULTILINE,
    )
    if m_tup:
        parsed_tup = tuple(int(m_tup.group(i)) for i in range(1, 5))
        if parsed_tup != tup:
            raise ValueError(
                f"APP_VERSION ({ver}) no coincide con APP_VERSION_TUPLE {parsed_tup} en {ver_file}"
            )
    return ver, tup


def check_version_consistency(root: Path = ROOT) -> list[str]:
    """Devuelve lista vacía si todos los artefactos coinciden con app/version.py."""
    ver, tup = _read_source_version(root)
    ver4 = ".".join(str(x) for x in tup)
    tup_py = f"({tup[0]}, {tup[1]}, {tup[2]}, {tup[3]})"
    errors: list[str] = []

    init_file = root / "app" / "__init__.py"
    init_src = init_file.read_text(encoding="utf-8")
    if "from app.version import APP_VERSION" not in init_src and f'__version__ = "{ver}"' not in init_src:
        errors.append(f"app/__init__.py no exporta la versión {ver} desde app.version")

    cfg_file = root / "app" / "config.py"
    cfg_src = cfg_file.read_text(encoding="utf-8")
    if "from app.version import APP_VERSION" not in cfg_src and f'APP_VERSION = "{ver}"' not in cfg_src:
        errors.append(f"app/config.py no re-exporta APP_VERSION={ver} desde app.version")

    vi_file = root / "build_scripts" / "version_info.txt"
    vi_src = vi_file.read_text(encoding="utf-8")
    for pattern, expected, label in (
        (r"filevers=\([^)]+\)", f"filevers={tup_py}", "filevers"),
        (r"prodvers=\([^)]+\)", f"prodvers={tup_py}", "prodvers"),
        (r"StringStruct\('FileVersion',\s*'[^']+'\)", f"StringStruct('FileVersion', '{ver4}')", "FileVersion"),
        (r"StringStruct\('ProductVersion',\s*'[^']+'\)", f"StringStruct('ProductVersion', '{ver4}')", "ProductVersion"),
    ):
        m = re.search(pattern, vi_src)
        if not m or m.group(0) != expected:
            errors.append(f"build_scripts/version_info.txt ({label}): esperado {expected}")

    iss_file = root / "build_scripts" / "Ailand.iss"
    iss_src = iss_file.read_text(encoding="utf-8")
    m_iss = re.search(r'^#define\s+MyAppVersion\s+"([^"]+)"', iss_src, re.MULTILINE)
    if not m_iss or m_iss.group(1) != ver:
        found = m_iss.group(1) if m_iss else "<ausente>"
        errors.append(f"build_scripts/Ailand.iss: MyAppVersion={found}, esperado {ver}")

    readme_file = root / "README.md"
    if readme_file.exists():
        readme_src = readme_file.read_text(encoding="utf-8")
        stale = [m.group(0) for m in re.finditer(r"Ailand-(\d+\.\d+\.\d+)-Setup\.exe", readme_src) if m.group(1) != ver]
        if stale:
            errors.append(f"README.md referencia instalador desactualizado: {', '.join(stale)} (esperado Ailand-{ver}-Setup.exe)")

    return errors


def sync_version_files(root: Path = ROOT) -> list[Path]:
    """Actualiza solo campos de versión en version_info.txt y Ailand.iss (preserva AppId y rutas)."""
    ver, tup = _read_source_version(root)
    ver4 = ".".join(str(x) for x in tup)
    tup_py = f"({tup[0]}, {tup[1]}, {tup[2]}, {tup[3]})"
    updated: list[Path] = []

    vi_file = root / "build_scripts" / "version_info.txt"
    vi_src = vi_file.read_text(encoding="utf-8")
    new_vi = re.sub(r"filevers=\([^)]+\)", f"filevers={tup_py}", vi_src)
    new_vi = re.sub(r"prodvers=\([^)]+\)", f"prodvers={tup_py}", new_vi)
    new_vi = re.sub(r"StringStruct\('FileVersion',\s*'[^']+'\)", f"StringStruct('FileVersion', '{ver4}')", new_vi)
    new_vi = re.sub(r"StringStruct\('ProductVersion',\s*'[^']+'\)", f"StringStruct('ProductVersion', '{ver4}')", new_vi)
    if new_vi != vi_src:
        vi_file.write_text(new_vi, encoding="utf-8")
        updated.append(vi_file)

    iss_file = root / "build_scripts" / "Ailand.iss"
    iss_src = iss_file.read_text(encoding="utf-8")
    new_iss = re.sub(
        r"^;\s*Script de Inno Setup 6 para instalar Ailand v[^\s]+",
        f"; Script de Inno Setup 6 para instalar Ailand v{ver}",
        iss_src,
        count=1,
        flags=re.MULTILINE,
    )
    new_iss = re.sub(
        r'^#define\s+MyAppVersion\s+"[^"]+"',
        f'#define MyAppVersion "{ver}"',
        new_iss,
        count=1,
        flags=re.MULTILINE,
    )
    if new_iss != iss_src:
        iss_file.write_text(new_iss, encoding="utf-8")
        updated.append(iss_file)

    return updated


def check_expected_tag(expected_tag: str, version: str) -> str | None:
    """Valida que el tag de release (ej. v4.7.1) coincida exactamente con APP_VERSION."""
    tag = expected_tag.strip()
    if tag.startswith("refs/tags/"):
        tag = tag[len("refs/tags/") :]
    expected = f"v{version}"
    if tag != expected:
        return f"Tag de release ({tag!r}) no coincide con APP_VERSION ({expected!r}) en app/version.py"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verifica/sincroniza la versión de Ailand desde app/version.py")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="Verifica consistencia de versión")
    group.add_argument("--sync", action="store_true", help="Sincroniza version_info.txt y Ailand.iss")
    parser.add_argument("--expected-tag", default="", help="Valida que el tag (ej. v4.7.1) coincida con APP_VERSION")
    args = parser.parse_args(argv)

    if args.sync:
        changed = sync_version_files(ROOT)
        for p in changed:
            print(f"SYNCED: {p.relative_to(ROOT)}")

    errors = check_version_consistency(ROOT)
    ver, _tup = _read_source_version(ROOT)
    if args.expected_tag:
        tag_err = check_expected_tag(args.expected_tag, ver)
        if tag_err:
            errors.append(tag_err)
    if errors:
        for err in errors:
            print(f"VERSION_MISMATCH: {err}", file=sys.stderr)
        return 1

    print(f"VERSION_CHECK_OK: {ver}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
