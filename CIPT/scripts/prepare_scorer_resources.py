#!/usr/bin/env python
"""Fetch official NLTK packages from a pinned revision; record exact hashes."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import urllib.request
import zipfile

REVISION = "550b6625bcef1f2abff2ff770a5a0d272c9c6b2a"
ROOT = Path(__file__).resolve().parents[1]


def prepare(out):
    resources = {}
    for category, name in (("tokenizers", "punkt"), ("tokenizers", "punkt_tab"),
                           ("corpora", "stopwords"), ("taggers", "averaged_perceptron_tagger_eng")):
        url = f"https://raw.githubusercontent.com/nltk/nltk_data/{REVISION}/packages/{category}/{name}.zip"
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
        dest = out / category
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for entry in archive.infolist():
                if not (dest / entry.filename).resolve().is_relative_to(dest.resolve()):
                    raise ValueError("Unexpected archive path")
            archive.extractall(dest)
        resources[name] = {"url": url, "sha256": hashlib.sha256(data).hexdigest()}
    (out / "resources.manifest.json").write_text(json.dumps(resources, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(resources))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "third_party/nltk_data")
    prepare(ap.parse_args().out)
