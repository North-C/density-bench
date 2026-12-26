"""Stage verified npm tarballs, then seed Yarn's v6 resolver cache in a networkless mount.
Run after extracting these images and suite/isolate.sh is available. Keep the entire
full preparation under 'timeout 300s'; --verify-only reads the seed with no subprocesses
or network use. The disposable seed fixtures do not replace any benchmark manifest.
"""

import argparse
import base64
import concurrent.futures
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import tarfile
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

SU = "alangpierce__sucrase-800"
SV = "ota-meshi__eslint-plugin-svelte-302"
DONOR = "formidablelabs__urql-410"
NODE_DONOR = "fabien0102__ts-to-zod-240"
NODE_ARM = "05a69ccdcb795f2a8b86c145e71a6a37cce84fccef5aaf25a8fe38bc9423e732"
NODE_X86 = "6295488653f0d93b0a157841746fef7e72cc4328cfb60c4bbe0ca2668a836ffd"
YARN_CLI = {
    SU: "443ed69e76443b89afddccfc9faec1ff16eb5e500979cc079c696dec4c3d94ee",
    SV: "d75ced833a69297c47615cc056eac3635e5e2cb19db0d28ae9fefcaa98f0d46b",
}
local = threading.local()


def locks(root):
    d = root / "bases" / SU / "sucrase"
    paths = [
        d / "benchmark/yarn.lock",
        *sorted(d.glob("integrations/*/yarn.lock")),
        d / "website/yarn.lock",
    ]
    assert len(paths) == 6
    records = {}
    for f in paths:
        text = f.read_text()
        count = 0
        for block in text.split("\n\n"):
            u = re.search(r'^  "?resolved"? "([^"]+)"', block, re.MULTILINE)
            if not u:
                continue
            count += 1
            x = urlsplit(u[1])
            integrity = re.search(r'^  "?integrity"? "?sha512-([A-Za-z0-9+/=]+)', block, re.MULTILINE)
            assert (
                integrity
                and x.scheme == "https"
                and x.netloc in {"registry.npmjs.org", "registry.yarnpkg.com"}
                and not x.query
            )
            match = re.fullmatch(r"/(?:(@[^/]+)/)?[^/]+/-/([^/]+\.tgz)", x.path)
            assert match and ".." not in x.path.split("/")
            name = (match[1] + "-" if match[1] else "") + match[2]
            sha = base64.b64decode(integrity[1], validate=True).hex()
            assert len(sha) == 128
            item = records.setdefault(name, {"path": x.path, "sha512": sha, "sha1": x.fragment})
            if item["path"] != x.path or item["sha512"] != sha:
                raise ValueError(name)
            if x.fragment:
                item["sha1"] = x.fragment
        assert count == len(re.findall(r'^  "?resolved"? ', text, re.MULTILINE))
    return records


def fetch(rec):
    conn = getattr(local, "conn", None)
    if not conn:
        local.conn = conn = http.client.HTTPSConnection("registry.npmjs.org", timeout=9)
    conn.request("GET", rec["path"])
    resp = conn.getresponse()
    if resp.status != 200:
        raise OSError("HTTP " + str(resp.status))
    return resp.read()


def mirror(root):
    records = locks(root)
    out = root / "prep/yarn-mirror"
    out.mkdir(exist_ok=True)
    caches = [p / "root/.npm/_cacache/content-v2/sha512" for p in (root / "bases").iterdir()]

    def copy(pair):
        name, rec = pair
        sha = rec["sha512"]
        dest = out / name

        def valid(buf):
            return hashlib.sha512(buf).hexdigest() == sha and (
                not rec["sha1"] or hashlib.sha1(buf).hexdigest() == rec["sha1"]
            )

        if dest.is_file() and valid(dest.read_bytes()):
            return "reuse"
        for cache in caches:
            src = cache / sha[:2] / sha[2:4] / sha[4:]
            if src.is_file() and not src.is_symlink():
                data = src.read_bytes()
                if valid(data):
                    dest.write_bytes(data)
                    return "cache"
        for i in range(3):
            if time.monotonic() > deadline:
                return "timeout"
            try:
                data = fetch(rec)
                if not valid(data):
                    return "hash-mismatch"
                dest.write_bytes(data)
                return "download"
            except (OSError, http.client.HTTPException) as e:
                if getattr(local, "conn", None):
                    local.conn.close()
                local.conn = None
                if i == 2:
                    return repr(e)
                time.sleep(0.35)

    print("locked", len(records), flush=True)
    from collections import Counter

    deadline = time.monotonic() + 263
    done = Counter()
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        for i, (name, result) in enumerate(zip(records, pool.map(copy, records.items())), 1):
            records[name]["status"] = result
            done[result] += 1
            if i % 100 == 0:
                print(i, done, flush=True)
    (root / "prep/yarn-records.json").write_text(json.dumps(records, indent=2) + "\n")
    print(done)
    if set(done) - {"reuse", "cache", "download"}:
        raise RuntimeError("Incomplete mirror: see yarn-records.json")
    return out


def ensure_idle(root):
    needle = [str(root / "bases" / n) for n in (SU, SV)]
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if (proc / "comm").read_text().strip() not in (
                "unshare",
                "ld.so",
                "bash",
                "python3",
                "node",
            ):
                continue
            # A zombie has no mount namespace and mountinfo may return EINVAL.
            if re.search(r"^State:\s+Z\b", (proc / "status").read_text(), re.M):
                continue
            line = (proc / "cmdline").read_bytes().decode(errors="replace")
            mounts = (proc / "mountinfo").read_text(errors="replace")
        except (FileNotFoundError, ProcessLookupError):
            continue
        if any(x in mounts or x in line for x in needle):
            raise RuntimeError(f"Active replay for one of these images: {proc.name}")


def digest(f):
    if f.is_symlink() or not f.is_file():
        raise ValueError(f)
    with f.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_node(root, f):
    donor = root / "bases" / NODE_DONOR
    status = (donor / "var/lib/dpkg/status").read_text()
    node = next(stanza for stanza in status.split("\n\n") if stanza.startswith("Package: nodejs\n"))
    expected = digest(donor / "usr/bin/node")
    if "Version: 20.20.2-1nodesource1" not in node or digest(f) != expected:
        raise ValueError("Expected matching NodeSource 20.20.2")
    if expected != {"aarch64": NODE_ARM, "x86_64": NODE_X86}[os.uname().machine]:
        raise ValueError("Wrong Node executable for the selected architecture")


def stage_yarn(root, case, cache):
    fs = root / "bases" / case
    opt = fs / "opt"
    tools = fs / "usr/local/bin"
    for path in (opt, tools):
        if path.resolve() != path or not path.is_dir():
            raise ValueError(path)
    dest = opt / "yarn"
    if case == SU:
        version = "1.22.22"
        donor = root / "bases" / DONOR / "usr/lib/node_modules/yarn"
        if not dest.exists():
            shutil.copytree(donor, dest)
        if not (opt / "yarn-mirror").exists():
            shutil.copytree(cache, opt / "yarn-mirror")
        for name, spec in locks(root).items():
            data = (opt / "yarn-mirror" / name).read_bytes()
            if hashlib.sha512(data).hexdigest() != spec["sha512"]:
                raise ValueError(name)
        rc = dest / ".yarnrc"
        config = 'yarn-offline-mirror "/opt/yarn-mirror"\nyarn-offline-mirror-pruning false\n'
        if not rc.exists():
            rc.write_text(config)
        if rc.read_text() != config:
            raise ValueError("Conflicting yarnrc")
    else:
        version = "1.22.19"
        package = json.loads((fs / "eslint-plugin-svelte/package.json").read_text())
        if package["packageManager"] != "yarn@" + version:
            raise ValueError("Svelte version mismatch")
        if not dest.exists():
            url = "https://registry.npmjs.org/yarn/-/yarn-1.22.19.tgz"
            with urllib.request.urlopen(url, timeout=20) as response:
                data = response.read()
            expected = "/0V5q0WbslqnwP91tirOvldvYISzaqhClxzyUKXYxs07yUILIs5jx/k6CFe8bvKSkds5w+eiOqta39Wk3WxdcQ=="
            if hashlib.sha512(data).digest() != base64.b64decode(expected):
                raise ValueError("Yarn archive hash mismatch")
            with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                for member in archive:
                    if not member.isfile() or not member.name.startswith(
                        ("package/", "yarn-v1.22.19/")
                    ):
                        continue
                    member.name = member.name.split("/", 1)[1]
                    archive.extract(member, dest, filter="data")
    if (
        digest(dest / "lib/cli.js") != YARN_CLI[case]
        or json.loads((dest / "package.json").read_text())["version"] != version
    ):
        raise ValueError("Unexpected Yarn")
    options = "--offline --non-interactive"
    if case == SU:
        options += " --use-yarnrc /opt/yarn/.yarnrc"
    script = f'#!/bin/sh\nexec /usr/bin/node /opt/yarn/bin/yarn.js {options} "$@"\n'
    if case == SU:
        folder = fs / "root/.local/bin"
        if folder.resolve() != folder:
            raise ValueError("Unsafe prefix")
        folder.mkdir(parents=True, exist_ok=True)
        for d in [folder.parent, folder]:
            os.chown(d, 0, 50700)
            d.chmod(0o775)
        node = tools / "node"
        source = root / "bases" / NODE_DONOR / "usr/bin/node"
        check_node(root, source)
        if not node.exists() and not node.is_symlink():
            shutil.copy2(source, node)
        check_node(root, node)
        old = script
        script = script.replace(
            "#!/bin/sh\n", "#!/bin/sh\nexport YARN_PREFIX=/root/.local PATH=/root/.local/bin:$PATH\n"
        )
        final = script.replace("exec /usr/bin/node ", "exec /usr/local/bin/node ")
        for tool in ("yarn", "yarnpkg"):
            wrapper = tools / tool
            if (
                wrapper.is_file()
                and not wrapper.is_symlink()
                and wrapper.read_text() in (old, script)
            ):
                wrapper.write_text(final)
        script = final
    for tool in ("yarn", "yarnpkg"):
        path = tools / tool
        if not path.exists() and not path.is_symlink():
            with path.open("x") as f:
                f.write(script)
            path.chmod(0o755)
        if path.is_symlink() or path.read_text() != script:
            raise ValueError("Conflicting " + str(path))
    print(
        case, version, "CLI SHA-256", hashlib.sha256((dest / "lib/cli.js").read_bytes()).hexdigest()
    )


def extra_specs(root):
    src = root / "bases" / SU / "sucrase"
    mirror_data = locks(root)
    deps = {}
    locked = {v["path"] for v in mirror_data.values()}
    for d in [src / "benchmark", *sorted((src / "integrations").glob("*"))]:
        for path, obj in json.loads((d / "package-lock.json").read_bytes())["packages"].items():
            if not path or not obj.get("resolved", "").startswith("https://registry.npmjs.org/"):
                continue
            x = urlsplit(obj["resolved"])
            if x.path not in locked:
                if not obj.get("optional") and not any(
                    k in path
                    for k in (
                        "bindings",
                        "file-uri-to-path",
                        "nan",
                        "@emnapi",
                        "@napi-rs",
                        "@tybys",
                        "tslib",
                    )
                ):
                    continue
                if not obj["integrity"].startswith("sha512-"):
                    raise RuntimeError("Expected sha512")
                sha = base64.b64decode(obj["integrity"][7:]).hex()
                deps[sha] = {
                    "path": x.path,
                    "sha512": sha,
                    "name": path.split("node_modules/")[-1],
                    "version": obj["version"],
                }
    return deps


def extras(root):
    deps = extra_specs(root)
    print("extras", len(deps), flush=True)
    seed = root / "prep/yarn-extra"
    seed.mkdir(exist_ok=True)

    def get(rec):
        sha = rec["sha512"]
        out = seed / sha
        if out.exists() and hashlib.sha512(out.read_bytes()).hexdigest() == sha:
            return
        for b in (root / "bases").iterdir():
            f = b / "root/.npm/_cacache/content-v2/sha512" / sha[:2] / sha[2:4] / sha[4:]
            if f.is_file() and hashlib.sha512(f.read_bytes()).hexdigest() == sha:
                shutil.copyfile(f, out)
                return
        for i in range(3):
            try:
                data = fetch(rec)
                if hashlib.sha512(data).hexdigest() != sha:
                    raise ValueError("extra hash mismatch")
                out.write_bytes(data)
                print("verified", rec["name"], rec["version"], flush=True)
                return
            except (OSError, http.client.HTTPException):
                if getattr(local, "conn", None):
                    local.conn.close()
                local.conn = None
                if i == 2:
                    raise

    (root / "prep/yarn-extra.json").write_text(json.dumps(deps, indent=2))
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        list(pool.map(get, deps.values()))
    print("extra downloaded", flush=True)
    return deps


def prepare_cache(root, deps):
    import subprocess
    import tempfile

    seed = root / "bases" / SU
    ensure_idle(root)
    cache = seed / "root/.cache/yarn/v6"
    if cache.exists() and len(list(cache.glob("npm-*/node_modules/**/.yarn-metadata.json"))) == len(
        deps
    ):
        return
    work = Path(tempfile.mkdtemp(dir=root / "results", prefix="yarn-check-"))
    print("Yarn cache work", work)
    runner = work / "runner"
    runner.mkdir(mode=0o755)
    (runner / "workdir").write_text("/sucrase\n")
    fixture = runner / "seed"
    fixture.mkdir()
    locks_text = ["# yarn lockfile v1", ""]
    second = {}
    main = {
        "name": "offline-cache-prep",
        "version": "1.0.0",
        "private": True,
        "dependencies": {},
        "devDependencies": {},
    }
    for sha, r in deps.items():
        v = r["version"]
        n = r["name"]
        assert re.fullmatch("(?:@[a-z0-9_.-]+/)?[a-z0-9_.-]+", n)
        data = (root / "prep/yarn-extra" / sha).read_bytes()
        if hashlib.sha512(data).hexdigest() != sha:
            raise ValueError("sha512")
        name = (n.split("/")[0] + "-" if n.startswith("@") else "") + Path(r["path"]).name
        f = seed / "opt/yarn-mirror" / name
        if not f.exists():
            f.write_bytes(data)
        assert f.read_bytes() == data
        url = "https://registry.npmjs.org" + r["path"] + "#" + hashlib.sha1(data).hexdigest()
        integrity = "sha512-" + base64.b64encode(bytes.fromhex(sha)).decode()
        locks_text.extend(
            [f'"{n}@{v}":', f'  version "{v}"', f'  resolved "{url}"', f"  integrity {integrity}", ""]
        )
        if n in main["dependencies"]:
            second[n] = v
        else:
            main["dependencies"][n] = v
    (fixture / "package.json").write_text(json.dumps(main))
    (fixture / "yarn.lock").write_text("\n".join(locks_text))
    other = runner / "other"
    other.mkdir()
    (other / "package.json").write_text(
        json.dumps(
            {
                "private": True,
                "name": "offline-prepare-extra",
                "version": "1.0.0",
                "dependencies": second,
            }
        )
    )
    shutil.copyfile(fixture / "yarn.lock", other / "yarn.lock")
    # Cache creation alone uses this synthetic fixture; measured commands use the real lockfile.
    cmd = "set -e; for k in seed other; do cp -r /runner/$k /tmp/$k; cd /tmp/$k; yarn --cache-folder /out/yarn --ignore-scripts --ignore-platform --ignore-engines --frozen-lockfile; done"
    with (work / "cache.log").open("wb") as log:
        subprocess.run(
            [
                "bash",
                str(root / "suite/isolate.sh"),
                str(seed),
                str(work),
                "176,178",
                "52601",
                "--",
                "/bin/bash",
                "-c",
                cmd,
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )
    built = work / "out/yarn/v6"
    entries = list(built.glob("npm-*/node_modules/**/.yarn-metadata.json"))
    print("cache entries", len(entries))
    cache.parent.mkdir(parents=True, exist_ok=True)
    ensure_idle(root)
    assert len(entries) == len(deps)
    if not cache.exists():
        cache.mkdir()
    for child in built.iterdir():
        if not (cache / child.name).exists():
            shutil.copytree(child, cache / child.name, symlinks=True)
    for f in [cache.parent, cache, *cache.rglob("*")]:
        if not f.is_symlink():
            os.chown(f, 0, 50700)
            f.chmod(f.stat().st_mode | (0o770 if f.is_dir() else 0o660))


def verify(root):
    seed = root / "bases" / SU
    check_node(root, seed / "usr/local/bin/node")
    mirror_path = seed / "opt/yarn-mirror"
    locked = locks(root)
    for name, item in locked.items():
        if hashlib.sha512((mirror_path / name).read_bytes()).hexdigest() != item["sha512"]:
            raise ValueError(name)
    extras = extra_specs(root)
    cache = seed / "root/.cache/yarn/v6"
    cached = set()
    for f in cache.glob("npm-*/node_modules/**/.yarn-metadata.json"):
        data = json.loads(f.read_text())
        if not data.get("remote"):
            continue
        sha = base64.b64decode(data["remote"]["integrity"].removeprefix("sha512-")).hex()
        if sha not in extras:
            continue
        rec = extras[sha]
        if (data["manifest"]["name"], data["manifest"]["version"]) != (rec["name"], rec["version"]):
            raise ValueError(f)
        tarname = (rec["name"].split("/")[0] + "-" if rec["name"].startswith("@") else "") + Path(
            rec["path"]
        ).name
        if hashlib.sha512((mirror_path / tarname).read_bytes()).hexdigest() != sha:
            raise ValueError(f)
        cached.add(sha)
    if cached != set(extras):
        raise ValueError("Incomplete Yarn resolver cache")
    changes = {
        "sucrase": {
            "node": "20.20.2",
            "node_source": NODE_DONOR,
            "original_node_sha256": digest(seed / "usr/bin/node"),
            "effective_node_sha256": digest(seed / "usr/local/bin/node"),
            "prefix": "/root/.local",
            "locked_tarballs": len(locked),
            "v6_cache_packages": len(cached),
        }
    }
    for case in [SU, SV]:
        fs = root / "bases" / case
        if digest(fs / "opt/yarn/lib/cli.js") != YARN_CLI[case]:
            raise ValueError(case)
        for tool in ["yarn", "yarnpkg"]:
            if "--offline" not in (fs / "usr/local/bin" / tool).read_text():
                raise ValueError(tool)
        changes[case] = {
            "yarn_version": json.loads((fs / "opt/yarn/package.json").read_text())["version"],
            "cli_sha256": YARN_CLI[case],
            "wrapper_sha256": digest(fs / "usr/local/bin/yarn"),
        }
    return changes


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--verify-only", action="store_true")
    args = p.parse_args()
    root = args.root.resolve()
    if not args.verify_only:
        if not __debug__:
            raise RuntimeError("Validation requires Python assertions")
        ensure_idle(root)
        cache = mirror(root)
        additional = extras(root)
        ensure_idle(root)
        for case in (SU, SV):
            stage_yarn(root, case, cache)
        prepare_cache(root, additional)
    print(json.dumps(verify(root), indent=2))
