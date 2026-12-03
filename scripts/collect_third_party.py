"""Recreate the two local third-party audit attachments for the reviewed Windows EXE."""

import argparse
import ast
import hashlib
import json
import re
import sys
import tarfile
from importlib import metadata
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from PyInstaller.archive.readers import CArchiveReader


ROOT = Path(__file__).resolve().parents[1]
LOCK = Path(__file__).with_name("third_party_0_9_1.json")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def fetch(item, cache):
    path = cache / item["name"]
    if not path.is_file():
        with urlopen(item["url"], timeout=90) as response:
            data = response.read()
        if sha(data) != item["sha256"]:
            raise ValueError(f"Upstream hash mismatch: {path.name}")
        path.write_bytes(data)
    if sha(path.read_bytes()) != item["sha256"]:
        raise ValueError(f"Cached file differs from the reviewed copy: {path.name}")
    return path


def package_material(archive, notices):
    modules = set(archive.open_embedded_archive("PYZ.pyz").toc)
    roots = {n.split(".", 1)[0] for n in modules} - sys.stdlib_module_names - {"ragflow_kb_builder"}
    owners = metadata.packages_distributions()
    distributions = {name for root in roots for name in owners[root]}
    packages = {}
    for name in sorted(distributions | {"pyinstaller", "pyinstaller-hooks-contrib"}):
        dist = metadata.distribution(name)
        # Keep original wheel notices verbatim, including licenses of bundled code.
        included = []
        for f in dist.files or ():
            lower = f.as_posix().lower()
            if ".." in f.parts or not ("/licenses/" in lower or "/sboms/" in lower or
                    re.search(r"(?:^|/)(licen[cs]e|notice|copying|copyright)(?:\.|$)", lower)):
                continue
            key = f"wheels/{dist.metadata['Name']}/{f.as_posix()}"
            notices[key] = Path(dist.locate_file(f)).read_bytes()
            included.append(key)
        if not included:
            raise ValueError(f"No license file collected for {name}")
        packages[dist.metadata["Name"]] = dict(version=dist.version, files=sorted(included),
            role="build tool / hook" if name.startswith("pyinstaller") else "PYZ module",
            project_urls=dist.metadata.get_all("Project-URL", []))
    return packages, sorted(modules)


def native_material(args, archive):
    entries = ast.literal_eval((args.build / "PKG-00.toc").read_text("utf-8"))[2]
    names = {"PYZ.pyz" if kind == "PYZ" else name for name, _, kind in entries if kind != "OPTION"}
    if names != set(archive.toc) or archive.extract("PYZ.pyz") != (args.build / "PYZ-00.pyz").read_bytes():
        raise ValueError("Build TOC/PYZ differs from EXE")
    files = []
    for name, source, kind in entries:
        if kind not in ("BINARY", "EXTENSION"):
            continue
        data = archive.extract(name)
        if data != Path(source).read_bytes():
            raise ValueError(f"Build input differs from embedded binary: {name}")
        # Omit build-machine paths, retaining the evidence relevant to redistributing the file.
        if Path(source).is_relative_to(sys.prefix):
            origin = "build virtual environment"
        elif Path(source).is_relative_to(sys.base_prefix):
            origin = "Windows CPython installation"
        else:
            origin = "external build-host runtime"
        files.append(dict(name=name.replace("\\", "/"), sha256=sha(data), origin=origin))
    return sorted(files, key=lambda f: f["name"])


def member(path, name):
    with tarfile.open(path) as tar:
        return tar.extractfile(name).read()


def save_zip(path, files):
    files["SHA256SUMS.txt"] = "".join(f"{sha(data)}  {key}\n" for key, data in sorted(files.items())).encode()
    with ZipFile(path, "w") as out:
        for name, data in sorted(files.items()):
            info = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_STORED if name.endswith((".gz", ".xz")) else ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            out.writestr(info, data)
    with ZipFile(path) as out:
        if out.testzip():
            raise ValueError(f"Damaged archive: {path.name}")
    print(sha(path.read_bytes()), path.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--build", required=True, type=Path, help="Matching PyInstaller TOC/PYZ directory")
    parser.add_argument("--cache", required=True, type=Path, help="Cache for hash-verified upstream originals")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    lock = json.loads(LOCK.read_bytes())
    if sha(args.exe.read_bytes()) != lock["exe_sha256"]:
        parser.error("The reviewed executable hash does not match this input.")
    args.cache.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    archive = CArchiveReader(str(args.exe))
    readme = (ROOT / "docs" / "third-party.md").read_bytes()
    notices = {"README.md": readme}
    sources = {"README.md": readme}
    packages, pyz = package_material(archive, notices)
    natives = native_material(args, archive)
    index = {"release": lock["version"], "executable_sha256": lock["exe_sha256"], "cpython": sys.version.split()[0],
             "packages": packages, "pyz_modules": pyz, "native_files": natives, "upstream": lock["upstream"]}
    notices["inventory.json"] = json_bytes(index)
    notices["runtime/CPython-Windows-LICENSE.txt"] = (Path(sys.base_prefix) / "LICENSE.txt").read_bytes()
    notices["runtime/Tk-license.terms"] = archive.extract("_tk_data\\license.terms")
    tkdnd = archive.extract("tkinterdnd2\\tkdnd\\win-x64\\tkdnd.tcl")
    notices["runtime/TkDND-original-header.txt"] = tkdnd.split(b"package require Tk", 1)[0]
    for item in lock["upstream"]:
        path = fetch(item, args.cache)
        if item["kind"] == "source":
            sources["source/" + path.name] = path.read_bytes()
        elif item["kind"] == "notice":
            notices["upstream/" + path.name] = path.read_bytes()
        # Reference-only upstream lxml archives contain two stylesheets with unclear permissions.
    iconv = args.cache / "libiconv-1.19.tar.gz"
    for file in ("COPYING", "COPYING.LIB"):
        notices[f"upstream/libiconv-{file}"] = member(iconv, f"libiconv-1.19/{file}")
    lxml = args.cache / "lxml-6.2.0-upstream.tar.gz"
    notices["upstream/lxml-elementtree.txt"] = member(lxml, "lxml-lxml-6.2.0/doc/licenses/elementtree.txt")
    sources["reviewed-inputs.json"] = json_bytes(lock)
    sources["build-environment.txt"] = "".join(f"{k}=={v['version']}\n" for k,v in sorted(packages.items())).encode()
    prefix = f"kb-builder-v{lock['version']}-third-party-"
    save_zip(args.out / (prefix + "notices.zip"), notices)
    save_zip(args.out / (prefix + "sources.zip"), sources)


if __name__ == "__main__":
    main()
