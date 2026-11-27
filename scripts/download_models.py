"""Download FaceGate's model files into ``models/``.

Two sets:

* ``--set research`` (default, ``make models``): SCRFD detector + ArcFace R50 from InsightFace's ``buffalo_l`` pack.
  Only ``det_10g.onnx`` and ``w600k_r50.onnx`` are kept. AdaFace is not redistributed as ONNX upstream — convert it
  with ``scripts/export_adaface_onnx.py``.
  LICENCE: InsightFace's pretrained packs are for non-commercial research use only.
* ``--set commercial`` (``make models-commercial``): YuNet detector (MIT, OpenCV Zoo), SFace recognizer
  (Apache 2.0, OpenCV Zoo) and AuraFace v1 recognizer (Apache 2.0, fal.ai). Each file is checked against a pinned
  SHA-256 so an upstream change can never silently swap the weights FaceGate was validated with.
  AuraFace's ``glintr100.onnx`` is saved as ``auraface_v1_r100.onnx`` so it is never confused with InsightFace's
  research-only model of the same name. AuraFace's repo also ships an InsightFace SCRFD detector; it is NOT
  downloaded (its licence is not stated) — YuNet is used instead.

See SECURITY.md before deploying either set.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

BUFFALO_URL = "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"
BUFFALO_KEEP = ("det_10g.onnx", "w600k_r50.onnx")

# out-name: (url, sha256)
COMMERCIAL = {
    "face_detection_yunet_2026may.onnx": (
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/"
        "face_detection_yunet_2026may.onnx",
        "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0",
    ),
    "face_recognition_sface_2021dec.onnx": (
        "https://huggingface.co/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
    "auraface_v1_r100.onnx": (
        "https://huggingface.co/fal/AuraFace-v1/resolve/main/glintr100.onnx",
        "a7933ea5330113b01c9b60351d8f4c33003f145d8470ac5f0e52ee2effe25c60",
    ),
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download_research(out: Path, force: bool) -> None:
    if not force and all((out / f).exists() for f in BUFFALO_KEEP):
        print(f"Models already present in {out}: {', '.join(BUFFALO_KEEP)}")
        return
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / "buffalo_l.zip"
        print(f"Downloading {BUFFALO_URL} (~280 MB)…")
        urllib.request.urlretrieve(BUFFALO_URL, zpath)  # noqa: S310 - fixed https URL
        with zipfile.ZipFile(zpath) as zf:
            for member in zf.namelist():
                name = Path(member).name
                if name in BUFFALO_KEEP:
                    with zf.open(member) as src, open(out / name, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    print(f"  ✓ {out / name}")
    missing = [f for f in BUFFALO_KEEP if not (out / f).exists()]
    if missing:
        raise SystemExit(f"Archive did not contain: {missing}")


def download_commercial(out: Path, force: bool) -> None:
    for name, (url, digest) in COMMERCIAL.items():
        dest = out / name
        if dest.exists() and not force and sha256(dest) == digest:
            print(f"  ✓ {dest} (already present)")
            continue
        tmp = dest.with_suffix(".part")
        print(f"Downloading {url}…")
        urllib.request.urlretrieve(url, tmp)  # noqa: S310 - fixed https URL
        got = sha256(tmp)
        if got != digest:
            tmp.unlink()
            raise SystemExit(f"Checksum mismatch for {name}: expected {digest}, got {got}. Not installed.")
        tmp.replace(dest)
        print(f"  ✓ {dest}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path("models"))
    ap.add_argument("--set", choices=["research", "commercial"], default="research", dest="which")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.which == "commercial":
        download_commercial(args.out, args.force)
    else:
        download_research(args.out, args.force)


if __name__ == "__main__":
    main()
