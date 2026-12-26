"""Static sanity checks for calibration and strict comparison against a reviewed run.

A non-zero test, grep or compiler status can be part of the recorded edit loop.
Keep those observations in the run signature. Only mark failures known to
invalidate the workload here; compare every status once the baseline is frozen.
"""
import hashlib
import re

# These projects have independently verified one-based command statuses.
_KNOWN_CODES = {
    "microsoft__mssql-jdbc-1838": {8: 2, 9: 1, 33: 1, 44: 1, 45: 1, 52: 1, 53: 1},
    "openrefine__openrefine-6161": {11: 1, 43: 1},
}
_MAVEN = re.compile(r"(?:^|&&\s+)(?:timeout\s+\d+s?\s+)?mvn\s+")
_BUILD = re.compile(r"(?:^|&&\s+|;\s+)(?:timeout\s+\d+s?\s+)?(?:go|npm|npx|yarn|pnpm|mvn|make|tsc)\s+")
_SHELL_MISSING = re.compile(
    r"(?m)^(?:[^\n:]+: )?(?:(?:line )?\d+: )?[\w./+-]+: (?:command )?not found\s*$"
)
_ENVIRONMENT = re.compile(
    r"go: (go\.mod|go\.work) requires go|spawn .+ EAGAIN|module lookup disabled by GOPROXY|go: toolchain not available|"
    r"Cannot access .+ in offline mode|Could not (?:resolve dependencies|transfer (?:metadata|artifact))|"
    r"(?:npm (?:ERR!|error) code (?:ENOTCACHED|ENETUNREACH|EAI_AGAIN|ENOTFOUND))|"
    r"(?m:^Downloading from [^:]+: https?://)|"
    r"no space left on device|too many open files|cannot allocate memory|"
    r"fatal: detected dubious ownership|error while loading shared libraries|"
    r"fatal error: (?:out of memory|runtime: out of memory|newosproc)|"
    r"JavaScript heap out of memory|java\.lang\.OutOfMemoryError",
    re.IGNORECASE,
)
_EMPTY = hashlib.sha256(b"").hexdigest()


def assess(instance_id, steps, patch):
    """Return workload-invalidating findings. Pass actual git diff HEAD output."""
    errors = []
    if not steps or [s["step"] for s in steps] != list(range(1, len(steps) + 1)):
        errors.append("missing or unordered steps")
    if not patch or not re.search(r"^diff --git ", patch, re.MULTILINE):
        errors.append("no tracked source diff against HEAD")
    observed = _KNOWN_CODES.get(instance_id)
    built, passed = [], []
    for s in steps:
        i, rc = s["step"], s["exit_code"]
        pipeline = s["pipeline"]
        status = [rc, *pipeline]
        if s["timeout"] or 124 in status:
            errors.append(f"{i}: timeout")
        elif rc is None or any(c is None or c < 0 or c in (126, 127, 137) for c in status):
            errors.append(f"{i}: tool, permission or process error {status}")
        elif observed is not None and rc != observed.get(i, 0):
            errors.append(f"{i}: unexpected shell status {rc}")
        if i == 1 and rc != 0:
            errors.append("workspace setup failed")

        first = s["action"].split("\n", 1)[0]
        # Nested shell commands can mask a missing executable with '|| true',
        # e.g. the localhost probe in NATS #5783. Avoid scanning echoed source.
        if _SHELL_MISSING.search(s["stderr"] or ""):
            errors.append(f"{i}: missing executable in shell")
        if _BUILD.search(first):
            out = (s["stdout"] or "") + "\n" + (s["stderr"] or "")
            if _ENVIRONMENT.search(out) or _SHELL_MISSING.search(s["stdout"] or ""):
                errors.append(f"{i}: dependency or resource error")
            if _MAVEN.search(first):
                # A trailing grep may return 1 even when Maven returned 0.
                if not pipeline and "|" in first:
                    errors.append(f"{i}: missing Maven pipeline status")
                elif (pipeline[0] if pipeline else rc) == 0:
                    passed.append(i)
                elif observed is not None:
                    errors.append(f"{i}: Maven failed")
                built.append(i)
    if built and not passed:
        errors.append("no Maven invocation succeeded")
    return errors


# Read-only probes ending in head, checked against the frozen trajectories.
# Do not normalize build/test pipelines: SIGPIPE can stop actual test work.
_HEAD_PROBES = {
    ("aftership__clickhouse-sql-parser-128", 9),
    ("alecthomas__kong-169", 63),
    ("apigee__registry-1142", 4),
    ("aquasecurity__tfsec-969", 20),
    ("bombsimon__wsl-108", 9),
    ("capricorn86__happy-dom-824", 8),
    ("fabien0102__ts-to-zod-240", 2),
    ("fhir__sushi-513", 66),
    ("gavv__httpexpect-230", 18),
    ("jhipster__generator-jhipster-9405", 19),
    ("kubernetes-sigs__cloud-provider-azure-892", 21),
    ("nats-io__nats-server-5783", 96),
    ("ontodev__robot-1225", 9),
    ("ota-meshi__eslint-plugin-regexp-285", 77),
    ("primefaces__primefaces-8980", 17),
    ("spoonlabs__gumtree-spoon-ast-diff-182", 74),
    ("typescript-eslint__tslint-to-eslint-config-712", 5),
    ("typescript-eslint__tslint-to-eslint-config-712", 91),
}


_GOFEED = 'mmcdole__gofeed-259'
_SIGPIPE = '57: go test exited 141 before head (SIGPIPE)'


def compare(instance_id, a, b, notes=None):
    """Compare two runs of the same case, including failures hidden by pipes."""
    errors = []
    for field in ("codes", "pipelines"):
        x, y = a[field], b[field]
        if not x or len(x) != len(y) or len(x) != len(a["codes"]):
            errors.append(f"{instance_id}: missing or different-length {field}")
            continue
        mismatches = []
        for i, (left, right) in enumerate(zip(x, y), 1):
            if left == right:
                continue
            if (field == 'pipelines' and instance_id == _GOFEED and i == 57
                    and left == [1, 0] and right == [141, 0]
                    and a['codes'][56] == b['codes'][56] == 0):
                errors.append(_SIGPIPE)
                continue
            if (field == "pipelines" and (instance_id, i) in _HEAD_PROBES
                    and len(left) == len(right) >= 2 and left[-1] == right[-1] == 0
                    and left[:-2] == right[:-2] and {left[-2], right[-2]} == {0, 141}
                    and a["stdout_sizes"][i-1] == b["stdout_sizes"][i-1] > 0
                    and a["codes"][i-1] == b["codes"][i-1] == 0):
                if notes is not None:
                    notes.append(f"{i}: head closed pipe {left} -> {right}")
                continue
            mismatches.append(str(i))
        if mismatches:
            errors.append(f"{instance_id}: {field} mismatch at " + ",".join(mismatches))
    digest = a["patch_sha256"]
    if not digest or digest == _EMPTY or digest != b["patch_sha256"]:
        errors.append(f"{instance_id}: missing or different patch")
    if not a.get("artifact_sha256") or a["artifact_sha256"] != b.get("artifact_sha256"):
        errors.append(f"{instance_id}: missing or different submitted patch")
    if a.get("image") != b.get("image"):
        errors.append(f"{instance_id}: different image from calibration")
    return errors


def outcome(record):
    """A recorded command deadline is a non-pass even on a usable replay."""
    if (len(record['codes']) != record['steps'] or len(record['pipelines']) != record['steps']
            or record.get('pid_limit_hits')):
        return 'unexpected'
    limits = [i for i, (rc, pipe) in enumerate(zip(record['codes'], record['pipelines']), 1)
              if rc == 124 or 124 in pipe]
    if record['instance_id'] == _GOFEED:
        if record['steps'] != 72 or record['codes'][56] != 0:
            return 'unexpected'
        if record['pipelines'][56] == [141, 0]:
            if (record['errors'] == [_SIGPIPE] and not limits
                    and record.get('launcher_rc') == 1 and not record.get('memory_failcnt')):
                return 'known_sigpipe'
            return 'unexpected'
        if record['pipelines'][56] != [1, 0]:
            return 'unexpected'
    if not record['errors']:
        return 'unexpected' if limits or record.get('launcher_rc') != 0 else 'matched'
    if (record['instance_id'] == 'nats-io__nats-server-5783'
            and limits == [89] and record['steps'] == 107 and record['errors'] == ['89: timeout']
            and record['codes'][88] == 0 and record['pipelines'][88] == [124, 0]
            and 59.9 <= record.get('step89_s', 0) < 300
            and record.get('launcher_rc') == 1 and not record.get('pid_limit_hits')):
        return 'known_timeout'
    return 'unexpected'
