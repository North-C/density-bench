"""Restore the tested arm64 Maven cache seeds. Run after prepare.py extract.
Provide a local registry holding the preloaded manifests as --registry, e.g. http://localhost:5500.
Runs on trusted image roots only. Never executes any command inside the image.
"""

import argparse
import hashlib
import json
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path

# Existing cache-producing layers; all paths selected below are ordinary files.
SEEDS = {
    # name: (registry repository, manifest digest, blob digest, expected JARs)
    "hipparchus-math__hipparchus-266": (
        "hipparchus-math-hipparchus",
        "64ce5c40b5a1f219e25ee264c963d2a4460e170a01c992051c9e705d35c35258",
        "572b023108a6a8eedf85a42c33625184d64d748b64d18bb3536b63824044c47d",
        197,
    ),
    "primefaces__primefaces-8980": (
        "primefaces-primefaces",
        "efe3c0c7aee456dbe45457b7572c57c8b8a1b1a48541565a0642575dfb4c3686",
        "3f4a30645c11d112983cb17c78d1c8066a45c95f3bf996e62579c6c5514ad9ec",
        282,
    ),
    "spoonlabs__gumtree-spoon-ast-diff-182": (
        "spoonlabs-gumtree-spoon-ast-diff",
        "ee597cf73efc1925729151418f7b4b621694d8dc22d861e8b716c3f58555f250",
        "33b418dca9c234e427d681611dda23f31329163b2e25e28da42363f7cd9d57cb",
        133,
    ),
    "wikidata__wikidata-toolkit-717": (
        "wikidata-wikidata-toolkit",
        "e4ce40d160c6dd76b5abfedf8026dc0ef31e281787f96a4aee7a275662703b14",
        "c4c0abc6d0aad5825ba8156e7c6068dc1134b8324cdefc1c7737723020571af5",
        347,
    ),
    "ontodev__robot-1225": (
        "ontodev-robot-rg234",
        "5a538a6a753659b290946446a00b71187e5a1a39112e7b85beb92224ee2a2448",
        "3cb595377fae9c863e8442d9a53c829f7eb39fa9696d0061182338d22438b62d",
        10,
    ),
}


def checksum(path):
    h = hashlib.sha256()
    for f in sorted(path.rglob("*")):
        if f.is_file():
            h.update(f.relative_to(path).as_posix().encode() + b"\0")
            with f.open("rb") as src:
                h.update(hashlib.file_digest(src, "sha256").digest())
    return h.hexdigest()


def add_missing(seed, target):
    added = []
    skipped = []
    for f in sorted(seed.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(seed)
        dst = target / rel
        if not dst.resolve().is_relative_to(target.resolve()):
            raise ValueError("Maven target escapes repository")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() or dst.is_symlink():
            skipped.append(str(rel))
            continue
        with f.open("rb") as src, dst.open("xb") as out:
            shutil.copyfileobj(src, out)
        added.append(str(rel))
    return {"added": added, "skipped": skipped}


def restore(root, registry, key, spec):
    repo, manifest, blob, count = spec
    prep = root / "prep"
    target = root / "bases" / key / "root/.m2/repository"
    record = prep / "java" / f"{key}.json"
    if not (prep / "ready" / f"{key}.json").is_file():
        raise ValueError("Extract image first: " + key)
    extra = key.startswith("ontodev__")
    dest = prep / "robot-extra" if extra else target
    if record.exists() and json.loads(record.read_text())["sha256"] == checksum(target):
        print("verified", key, len(list(target.rglob("*.jar"))), flush=True)
        return
    if (
        dest.is_symlink()
        or target.is_symlink()
        or not target.resolve().is_relative_to((root / "bases" / key).resolve())
    ):
        raise ValueError("Unsafe Maven repository")
    if (
        not extra
        and target.exists()
        and any(f.is_file() and not f.name.endswith(".lastUpdated") for f in target.rglob("*"))
    ):
        raise ValueError("Cannot augment already populated repository: " + str(target))
    url = registry.rstrip("/") + "/v2/" + repo + "/"
    req = urllib.request.Request(
        url + "manifests/sha256:" + manifest,
        headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"},
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        body = response.read()
    if hashlib.sha256(body).hexdigest() != manifest:
        raise ValueError("Manifest mismatch")
    (desc,) = [layer for layer in json.loads(body)["layers"] if layer["digest"] == "sha256:" + blob]
    with tempfile.TemporaryDirectory(dir=prep) as tmp:
        archive = Path(tmp) / "layer.tgz"
        with (
            urllib.request.urlopen(url + "blobs/sha256:" + blob, timeout=90) as response,
            archive.open("wb") as f,
        ):
            shutil.copyfileobj(response, f)
        with archive.open("rb") as src:
            if (
                archive.stat().st_size != desc["size"]
                or hashlib.file_digest(src, "sha256").hexdigest() != blob
            ):
                raise ValueError("Layer mismatch")
        with tarfile.open(archive) as tf:
            for member in tf:
                if not member.name.startswith("root/.m2/repository/") or member.isdir():
                    continue
                if not member.isfile() or ".wh." in member.name:
                    raise ValueError("Non-additive Maven layer")
                tf.extract(member, tmp, filter="data")
        seed = Path(tmp) / "root/.m2/repository"
        if len(list(seed.rglob("*.jar"))) != count:
            raise ValueError("JAR count mismatch")
        result = {
            "instance_id": key,
            "repository": repo,
            "manifest_sha256": manifest,
            "layer_sha256": blob,
            "jars": count,
            "files": sum(1 for x in seed.rglob("*") if x.is_file()),
            "sha256": checksum(seed),
        }
        target.parent.mkdir(parents=True, exist_ok=True)
        if extra:
            seed.rename(dest)
            seed = dest
        if target.exists():
            result["existing_jars"] = len(list(target.rglob("*.jar")))
            result["before_sha256"] = checksum(target)
            result["seed_sha256"] = result["sha256"]
            result.update(add_missing(seed, target))
            result["sha256"] = checksum(target)
        else:
            seed.rename(target)
        result["final_jars"] = len(list(target.rglob("*.jar")))
        if result["final_jars"] != count + result.get("existing_jars", 0):
            raise ValueError("Unexpected resulting JAR count")
        record.write_text(json.dumps(result, indent=2) + "\n")
        print("installed", key, result["final_jars"], result["sha256"], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--registry", required=True)
    a = p.parse_args()
    (a.root / "prep/java").mkdir(exist_ok=True)
    for key, spec in SEEDS.items():
        restore(a.root, a.registry, key, spec)
