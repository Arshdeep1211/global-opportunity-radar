"""Create a reproducible source ZIP without local data or credentials."""
import argparse
import hashlib
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
FILES = {
    ".gitignore", "ARCHITECTURE.md", "ASVS_REVIEW.md", "CONTRIBUTING.md", "DATA_SOURCES.md",
    "LICENSE", "README.md", "ROADMAP.md", "SECURITY.md", "SECURITY_AUDIT.md", "THREAT_MODEL.md",
    "product blueprint.md", "pyproject.toml", "requirements-jobs.txt",
    "config/munich.json", "config/munich-offline.json", "config/demo.json",
    "docs/DEMO.md", "docs/screenshots/demo-dashboard.png",
    ".github/dependabot.yml", ".github/workflows/ci.yml",
    "samples/companies.csv", "samples/opportunities.json",
    "scripts/build_release.py", "scripts/update_osm_extract.py",
    "tests/test_core.py",
    "src/opportunity_radar/__init__.py", "src/opportunity_radar/cli.py",
    "src/opportunity_radar/controller.py", "src/opportunity_radar/countries.py",
    "src/opportunity_radar/digest.py", "src/opportunity_radar/geo.py",
    "src/opportunity_radar/geocoding.py", "src/opportunity_radar/models.py",
    "src/opportunity_radar/normalize.py", "src/opportunity_radar/safe_network.py",
    "src/opportunity_radar/scoring.py", "src/opportunity_radar/shortlist.py",
    "src/opportunity_radar/storage.py", "src/opportunity_radar/web.py",
    "src/opportunity_radar/providers/__init__.py",
    "src/opportunity_radar/providers/base.py",
    "src/opportunity_radar/providers/companies.py",
    "src/opportunity_radar/providers/freelance.py",
    "src/opportunity_radar/providers/jobs.py",
    "src/opportunity_radar/web/app.css", "src/opportunity_radar/web/app.js",
    "src/opportunity_radar/web/index.html",
}


def release_files():
    missing = [name for name in FILES if not (ROOT / name).is_file()]
    if missing:
        raise FileNotFoundError("Release is missing required files: " + ", ".join(sorted(missing)))
    for name in sorted(FILES):
        path = ROOT / name
        if path.is_symlink():
            raise ValueError(f"Release file may not be a symlink: {name}")
        yield path


def verify_tracked_files():
    """Fail CI if a tracked project file is missing from the release manifest."""
    result = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT,
                            capture_output=True, check=True)
    tracked = {name.decode("utf-8") for name in result.stdout.split(b"\0") if name}
    omitted = sorted(tracked - FILES)
    untracked = sorted(FILES - tracked)
    if omitted or untracked:
        raise ValueError("Release manifest mismatch: omitted=" + repr(omitted) +
                         "; untracked=" + repr(untracked))


def build(output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=9) as archive:
        for path in release_files():
            relative = Path("global-opportunity-radar") / path.relative_to(ROOT)
            info = ZipInfo(str(relative), date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(output) as archive:
        if archive.testzip(): raise RuntimeError("Release ZIP failed integrity check")
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    (output.parent / (output.name + ".sha256")).write_text(f"{digest}  {output.name}\n", encoding="ascii")
    return digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "global-opportunity-radar.zip")
    parser.add_argument("--verify-tracked", action="store_true", help="Require all tracked files in the release manifest")
    args = parser.parse_args()
    if args.verify_tracked:
        verify_tracked_files()
    print(f"SHA-256: {build(args.output)}")
