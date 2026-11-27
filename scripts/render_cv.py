"""Render a self-contained CV into a new directory, preserving diagnostics."""

import argparse
import os
import re
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import yaml

EXPERIENCE_ENTRY = {
    "main_column": "**POSITION** | COMPANY\nSUMMARY\nHIGHLIGHTS",
    "date_and_location_column": "LOCATION\nDATE",
}
LOCALES = {"en": "english", "fr": "french"}


def apply_required_settings(data: dict, revision_name: str) -> None:
    """Enforce rendering.md rules: no footer/top note, title-first headers, revision locale."""
    design = data.setdefault("design", {})
    for key in ("page", "templates", "entries"):
        if not isinstance(design.setdefault(key, {}), dict):
            raise ValueError(f"Expected design.{key} to be a mapping")
    design["page"].update(show_footer=False, show_top_note=False)
    design["templates"].setdefault("experience_entry", dict(EXPERIENCE_ENTRY))
    design["entries"].setdefault("degree_width", "2cm")
    match = re.fullmatch(r"(en|fr)-v[1-9][0-9]*", revision_name)
    if match:
        locale = data.setdefault("locale", {})
        if not isinstance(locale, dict):
            raise ValueError("Expected locale to be a mapping")
        expected = LOCALES[match.group(1)]
        if locale.setdefault("language", expected) != expected:
            raise ValueError(f"locale.language must be {expected} for revision {revision_name}")


def render(source: Path, output: Path) -> Path:
    source, output = source.resolve(), output.resolve()
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("cv"), dict):
        raise ValueError("Expected a YAML mapping with a cv mapping")
    if not isinstance(data["cv"].get("name"), str) or not data["cv"]["name"].strip():
        raise ValueError("A confirmed candidate name is required")
    if "design" in data and not isinstance(data["design"], dict):
        raise ValueError("Expected design to be a mapping")
    if data["cv"].get("photo"):
        raise ValueError("Photo assets are unsupported by this initial self-contained renderer")
    if data.get("design", {}).get("theme", "classic") not in {
        "classic", "harvard", "engineeringresumes", "engineeringclassic", "sb2nov", "moderncv"
    }:
        raise ValueError("Use a supported built-in RenderCV 2.8 theme")
    if version("rendercv") != "2.8":
        raise RuntimeError("Install the pinned RenderCV 2.8 dependencies")
    apply_required_settings(data, source.parent.name)
    output.mkdir(parents=True, exist_ok=False)
    # Avoid input-controlled output paths and command settings. All formats stay here.
    data["settings"] = {}
    local_source = output / "cv.yaml"
    local_source.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    command = [sys.executable, "-m", "rendercv", "render", str(local_source)]
    for kind, filename in [("pdf", "cv.pdf"), ("typst", "cv.typ"), ("markdown", "cv.md"), ("html", "cv.html"), ("png", "cv.png")]:
        command.extend([f"--{kind}-path", str(output / filename)])
    scratch = output / ".tmp"
    scratch.mkdir()
    environment = {**os.environ, "TEMP": str(scratch), "TMP": str(scratch), "TMPDIR": str(scratch), "PYTHONUTF8": "1"}
    try:
        result = subprocess.run(command, cwd=output, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=120)
    except subprocess.TimeoutExpired as error:
        captured = error.stdout or ""
        if isinstance(captured, bytes):
            captured = captured.decode("utf-8", errors="replace")
        (output / "render.log").write_text(f"{captured}\nRenderCV timed out after {error.timeout} seconds.\n", encoding="utf-8")
        raise
    (output / "render.log").write_text(result.stdout, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(f"RenderCV failed ({result.returncode}): {result.stdout}")
    pdf = output / "cv.pdf"
    if not pdf.exists() or not pdf.read_bytes().startswith(b"%PDF-"):
        raise RuntimeError("RenderCV returned without a valid PDF header")
    return pdf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, help="Must not exist; use a new revision directory")
    args = parser.parse_args()
    try:
        print(render(args.source, args.output))
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired, yaml.YAMLError) as error:
        parser.exit(1, f"Rendering failed: {error}\n")


if __name__ == "__main__":
    main()
