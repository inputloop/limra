#!/usr/bin/env python3
"""Unpack LIMRA's LDEx release packages into vendor/ldex/ (which git ignores).

    python3 scripts/ldex_vendor.py PACKAGE [PACKAGE ...]

A PACKAGE is an LDEx release .zip as downloaded from limra.com/ldex_download, a folder of them,
or a .7z holding them (needs the `7z` command or the py7zr module).  Each release is unpacked to
vendor/ldex/<release name>/ and every file is hashed into vendor/ldex/MANIFEST.sha256.

Why vendor/ and not git: LIMRA's Grant of License allows free use "for the sole purpose of
implementing industry-compliant, integration solutions" and forbids "any resale or further
distribution" and any modification.  So this repository never carries LIMRA's files; each
developer fetches them under their own acceptance of the license.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEST = os.environ.get("LDEX_HOME", os.path.join(HERE, "vendor", "ldex"))


def zips_in(path, work):
    if os.path.isdir(path):
        return [os.path.join(path, f) for f in sorted(os.listdir(path)) if f.lower().endswith(".zip")]
    if path.lower().endswith(".zip"):
        return [path]
    if path.lower().endswith(".7z"):
        out = os.path.join(work, "7z")
        os.makedirs(out)
        if shutil.which("7z"):
            subprocess.run(["7z", "x", "-y", "-o" + out, path], check=True, stdout=subprocess.DEVNULL)
        else:
            try:
                import py7zr
            except ImportError:
                sys.exit("cannot open %s: install p7zip (the 7z command) or `pip install py7zr`" % path)
            with py7zr.SevenZipFile(path) as z:
                z.extractall(out)
        found = []
        for d, _, fs in os.walk(out):
            found += [os.path.join(d, f) for f in sorted(fs) if f.lower().endswith(".zip")]
        return found
    sys.exit("not a .zip, .7z or folder: %s" % path)


def safe_extract(zpath, dest):
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            target = os.path.realpath(os.path.join(dest, info.filename))
            if not target.startswith(os.path.realpath(dest) + os.sep):
                sys.exit("refusing %s: entry %r escapes the folder" % (zpath, info.filename))
        z.extractall(dest)


def main(args):
    if not args:
        sys.exit(__doc__)
    os.makedirs(DEST, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        for a in args:
            for zp in zips_in(a, work):
                name = os.path.splitext(os.path.basename(zp))[0]
                dest = os.path.join(DEST, name)
                if os.path.isdir(dest):
                    shutil.rmtree(dest)
                os.makedirs(dest)
                safe_extract(zp, dest)
                print("unpacked %s" % name)
    lines = []
    for d, _, fs in sorted(os.walk(DEST)):
        for f in sorted(fs):
            p = os.path.join(d, f)
            if f == "MANIFEST.sha256":
                continue
            with open(p, "rb") as fh:
                lines.append("%s  %s" % (hashlib.sha256(fh.read()).hexdigest(), os.path.relpath(p, DEST)))
    with open(os.path.join(DEST, "MANIFEST.sha256"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("%d files in %s (MANIFEST.sha256 written)" % (len(lines), DEST))


if __name__ == "__main__":
    main(sys.argv[1:])
