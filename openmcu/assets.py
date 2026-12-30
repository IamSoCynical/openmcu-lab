"""Pinned upstream model assets with a SHA-256 lockfile and offline-only verification.

Assets are cached under .local/assets/<name>/ by default (never committed or shipped in
the preview zip). Remote ApplySVD URLs inside .repl files are commented out on import;
both the raw upstream SHA-256 and the stored (sanitized) file SHA-256 are recorded.

Sources supported:
- local directory tree (e.g. the unpacked Renode portable platforms/ root)
- local git repository at a pinned tag/commit (reads blobs via git show, resolves commit)
- pinned GitHub raw HTTP (refuses mutable branch names such as main/master/HEAD)
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

ALLOWED_SPDX = ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC")
MUTABLE_REFS = {"", "HEAD", "main", "master", "latest", "dev", "develop"}
FORMAT_VERSION = 1
SVD_URL = re.compile(r"\bApplySVD\s+@?(https?://[^\s\"']+)")
USING = re.compile(r'^\s*using\s+"([^"]+)"')


def safe_name(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", name or "") or name in (".", ".."):
        raise ValueError(f"Unsafe asset bundle name {name!r} (use letters, digits, '.', '_' or '-')")
    return name


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def clean_relpath(value):
    posix = PurePosixPath(str(value).replace("\\", "/"))
    if posix.is_absolute() or not posix.parts or any(p in ("..", "") for p in posix.parts):
        raise ValueError(f"Unsafe asset relative path: {value!r}")
    return posix.as_posix()


def sanitize_repl(text):
    """Comment out active remote ApplySVD lines; return (text, urls, using_refs)."""
    output = []
    removed = []
    using = []
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        if stripped.startswith("//"):
            output.append(line)
            continue
        match = SVD_URL.search(line)
        if match:
            indent = line[: len(line) - len(stripped)]
            newline = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
            body = line.strip().rstrip("\r\n")
            output.append(f"{indent}// [offline-lock removed remote ApplySVD] {body}{newline}")
            removed.append(match.group(1))
            continue
        using_match = USING.match(line)
        if using_match:
            using.append(clean_relpath(using_match.group(1)))
        output.append(line)
    return "".join(output), removed, using


def _resolve_using(referrer, target):
    target = clean_relpath(target)
    # Renode resolves `using "platforms/..."` from the platform root, or relative to the file.
    candidates = [target, (PurePosixPath(referrer).parent / target).as_posix()]
    for item in candidates:
        try:
            yield clean_relpath(item)
        except ValueError:
            continue


def _resolve_local_using(origin_dir, referrer, target):
    for rel in _resolve_using(referrer, target):
        if (origin_dir / rel).is_file():
            return rel
    raise ValueError(f"Cannot resolve `using \"{target}\"` from {referrer} under {origin_dir}")


def _http_get(url, timeout=30):
    request = urllib.request.Request(url, headers={"User-Agent": "OpenMCU-Lab-asset-lock/1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def github_raw_base(repo, ref):
    cleaned = (repo or "").strip().rstrip("/")
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    if cleaned.startswith("https://github.com/"):
        owner_repo = cleaned[len("https://github.com/"):]
    else:
        owner_repo = cleaned
    parts = owner_repo.split("/")
    if len(parts) != 2 or not all(parts):
        raise ValueError(f"Repo must look like owner/name or https://github.com/owner/name: {repo!r}")
    return f"https://raw.githubusercontent.com/{parts[0]}/{parts[1]}/{urllib.parse.quote(ref)}/"


def _license_record(spdx, license_name, license_bytes):
    redistributable = spdx in ALLOWED_SPDX
    return ({"spdx": spdx, "redistributable": redistributable,
             "license": {"file": clean_relpath(license_name), "sha256": sha_bytes(license_bytes)}},
            license_bytes)


def _save_bundle(name, files_raw, meta, license_bytes, cache_dir):
    """files_raw: list of (upstream_path, raw_bytes, fetch_child_using_callable)."""
    dest = Path(cache_dir).resolve() / safe_name(name)
    if dest.exists():
        # Never merge silently with a previous asset; remove only our own lock-named bundle.
        import shutil
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    (dest / "files").mkdir()
    lic_name = meta.pop("license_name")
    (dest / lic_name).write_bytes(license_bytes)
    license_meta = {"file": lic_name, "sha256": sha_bytes(license_bytes)}
    spdx = meta["spdx"]
    entries = []
    removed_all = []
    for upstream_path, raw, _ in files_raw:
        rel = clean_relpath(upstream_path)
        local_rel = "files/" + rel
        sanitized = False
        urls = []
        payload = raw
        if rel.endswith(".repl"):
            text, urls, _ = sanitize_repl(raw.decode("utf-8"))
            payload = text.encode("utf-8")
            sanitized = bool(urls)
        target = dest / local_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        removed_all.extend(urls)
        entries.append({
            "upstream_path": rel,
            "local_path": local_rel,
            "upstream_sha256": sha_bytes(raw),
            "sha256": sha_bytes(payload),
            "bytes": len(payload),
            "sanitized": sanitized,
            "removed_remote_svd": urls,
        })
    entries.sort(key=lambda item: item["upstream_path"])
    lock = {
        "format_version": FORMAT_VERSION,
        "name": name,
        "source": meta["source"],
        "spdx": spdx,
        "redistributable": spdx in ALLOWED_SPDX,
        "license": license_meta,
        "files": entries,
        "policy": "offline cache only; run/check never downloads assets; verify checks local SHA-256",
    }
    (dest / "assets.lock.json").write_text(
        json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    result = verify_asset(dest)
    result["redistributable"] = lock["redistributable"]
    result["license_file"] = str(dest / lic_name)
    return result


def _expand_bundle(read_blob, using_resolver, initial_paths, license_bytes, license_name, spdx, source_meta, name, cache_dir):
    seen = {}
    queue = [clean_relpath(p) for p in initial_paths]
    if not queue:
        raise ValueError("At least one --file upstream path is required")
    lic_info, _ = _license_record(spdx, license_name, license_bytes)
    while queue:
        rel = queue.pop(0)
        if rel in seen:
            continue
        raw = read_blob(rel)
        if len(raw) == 0:
            raise ValueError(f"Empty upstream asset: {rel}")
        if rel.endswith(".repl"):
            text, _, using = sanitize_repl(raw.decode("utf-8"))
            for target in using:
                resolved = using_resolver(rel, target)
                if resolved not in seen:
                    queue.append(resolved)
        seen[rel] = raw
    files_raw = [(rel, raw, None) for rel, raw in sorted(seen.items())]
    meta = dict(source_meta, spdx=lic_info["spdx"], license_name=license_name)
    return _save_bundle(name, files_raw, meta, license_bytes, cache_dir)


def fetch_local(name, source_dir, paths, license_file, spdx, cache_dir, origin_label=None,
                archive_sha256=None, commit=None):
    origin = Path(source_dir).resolve()
    license_bytes = Path(license_file).read_bytes()
    if commit and not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("--commit must be a full 40-character hex commit SHA")

    def read_blob(rel):
        return (origin / clean_relpath(rel)).read_bytes()

    def using_resolver(referrer, target):
        return _resolve_local_using(origin, referrer, target)

    source = {"kind": "local", "origin_label": origin_label or origin.name,
              "requested_ref": None, "resolved_commit": commit, "archive_sha256": archive_sha256}
    return _expand_bundle(read_blob, using_resolver, paths, license_bytes,
                          Path(license_file).name, spdx, {"source": source}, name, cache_dir)


def _git(args, repo):
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          timeout=30, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise ValueError(f"git {' '.join(args)} failed: {proc.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return proc.stdout


def fetch_git(name, git_repo, paths, ref, spdx, cache_dir, license_file=None, license_path=None, repo_url=None):
    commit = _git(["rev-parse", "--verify", f"{ref}^{{commit}}"], git_repo).decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError(f"Ref {ref!r} did not resolve to a commit SHA")
    if bool(license_file) == bool(license_path):
        raise ValueError("Specify exactly one of license_file or license_path for git assets")

    def read_blob(rel):
        return _git(["show", f"{commit}:{clean_relpath(rel)}"], git_repo)

    def using_resolver(referrer, target):
        # In upstream Renode repos `platforms/...` paths are rooted at repo root.
        for rel in _resolve_using(referrer, target):
            try:
                _git(["cat-file", "-e", f"{commit}:{rel}"], git_repo)
                return rel
            except ValueError:
                continue
        raise ValueError(f"Cannot resolve `using \"{target}\"` from {referrer} at {commit}")

    lic_bytes = Path(license_file).read_bytes() if license_file else read_blob(license_path)
    lic_name = Path(license_file).name if license_file else clean_relpath(license_path).split("/")[-1]
    source = {"kind": "git", "repo": repo_url, "requested_ref": ref, "resolved_commit": commit,
              "archive_sha256": None}
    return _expand_bundle(read_blob, using_resolver, paths, lic_bytes, lic_name, spdx,
                          {"source": source}, name, cache_dir)


def fetch_http(name, repo, paths, ref, spdx, cache_dir, license_path, fetcher=None):
    if ref in MUTABLE_REFS:
        raise ValueError(f"Ref {ref!r} is a mutable branch; pin a tag or exact commit SHA")
    if not license_path:
        raise ValueError("HTTP assets require --license-path to archive the upstream license")
    get = fetcher or _http_get
    base = github_raw_base(repo, ref)
    blob_cache = {}

    def read_blob(rel):
        path = clean_relpath(rel)
        if path not in blob_cache:
            blob_cache[path] = get(base + urllib.parse.quote(path))
        return blob_cache[path]

    def using_resolver(referrer, target):
        # Probe deterministic candidate paths by fetching (HTTP has no cheap exists check).
        for rel in _resolve_using(referrer, target):
            try:
                read_blob(rel)
                return rel
            except Exception:
                continue
        raise ValueError(f"Cannot fetch `using \"{target}\"` from {referrer} at {ref}")

    lic_bytes = read_blob(license_path)
    lic_name = clean_relpath(license_path).split("/")[-1]
    source = {"kind": "http", "repo": repo, "requested_ref": ref, "resolved_commit": None,
              "archive_sha256": None, "raw_base": base}
    return _expand_bundle(read_blob, using_resolver, paths, lic_bytes, lic_name, spdx,
                          {"source": source}, name, cache_dir)


def verify_asset(directory):
    """Offline verification: lock structure, hashes, sizes, LICENSE and no live remote SVD."""
    directory = Path(directory).resolve()
    lock_path = directory / "assets.lock.json"
    if not lock_path.is_file():
        raise ValueError(f"Missing assets.lock.json in {directory}")
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    if lock.get("format_version") != FORMAT_VERSION or not isinstance(lock.get("name"), str):
        raise ValueError("Unsupported assets.lock.json format")
    if not isinstance(lock.get("spdx"), str) or not lock["spdx"]:
        raise ValueError("Invalid SPDX identifier in lock")
    lic = lock.get("license") or {}
    lic_path = directory / clean_relpath(lic.get("file", ""))
    if not lic_path.is_file() or sha_bytes(lic_path.read_bytes()) != lic.get("sha256"):
        raise ValueError("License text missing or hash mismatch")
    entries = lock.get("files")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Lock lists no asset files")
    expected_paths = set()
    removed_urls = []
    for item in entries:
        local_rel = clean_relpath(item["local_path"])
        if local_rel in expected_paths:
            raise ValueError(f"Duplicate local path in lock: {local_rel}")
        expected_paths.add(local_rel)
        target = directory / local_rel
        if not target.is_file():
            raise ValueError(f"Missing cached file: {local_rel}")
        data = target.read_bytes()
        if len(data) != item["bytes"] or sha_bytes(data) != item["sha256"]:
            raise ValueError(f"Cached file hash/size mismatch: {local_rel}")
        if not re.fullmatch(r"[0-9a-f]{64}", item.get("upstream_sha256", "")):
            raise ValueError(f"Missing upstream SHA-256 for {local_rel}")
        if local_rel.endswith(".repl"):
            _, active_urls, _ = sanitize_repl(data.decode("utf-8"))
            if active_urls:
                raise ValueError(f"Active remote ApplySVD URL still present in {local_rel}")
        removed_urls.extend(item.get("removed_remote_svd", []))
    actual_paths = {"files/" + p.relative_to(directory / "files").as_posix()
                    for p in (directory / "files").rglob("*") if p.is_file()}
    if actual_paths != expected_paths:
        raise ValueError(f"Unlisted or extra files under files/: {sorted(actual_paths ^ expected_paths)}")
    spdx = lock.get("spdx", "")
    return {"name": lock["name"], "ok": True, "files": len(entries), "spdx": spdx,
            "redistributable": spdx in ALLOWED_SPDX, "resolved_commit": (lock.get("source") or {}).get("resolved_commit"),
            "removed_remote_svd_count": len(removed_urls)}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Pin upstream Renode model assets and verify them offline (cache lives in .local/assets).")
    sub = parser.add_subparsers(dest="action", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--name", required=True, help="Asset bundle name (used as .local/assets/<name> directory)")
    common.add_argument("--cache-dir", default=None, help="Default: .local/assets under the project root")
    add = sub.add_parser("add", parents=[common], help="Fetch/import files once and write assets.lock.json")
    source_group = add.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--from-local", type=Path, help="Local root directory of upstream files")
    source_group.add_argument("--git-repo", type=Path, help="Local git repository (pinned via git show, offline)")
    source_group.add_argument("--repo", help="GitHub repo owner/name or URL; downloads raw files at pinned --ref")
    add.add_argument("--ref", help="Tag or commit SHA (required; HTTP refuses mutable branches like main/master)")
    add.add_argument("--commit", help="Known upstream 40-hex commit SHA to record for --from-local imports")
    add.add_argument("--archive-sha256", help="SHA-256 of the release archive (e.g. Renode portable ZIP)")
    add.add_argument("--origin-label", help="Human label for the local source (e.g. renode-1.17.1-portable)")
    add.add_argument("--file", action="append", required=True, dest="files",
                     help="Upstream relative path (.repl pulls its using chain automatically); repeatable")
    add.add_argument("--spdx", required=True, help="SPDX license id, e.g. MIT (non-allowlisted marked non-redistributable)")
    add.add_argument("--license-file", type=Path, help="Local LICENSE text file to archive into the bundle")
    add.add_argument("--license-path", help="Upstream relative LICENSE path (git/HTTP sources)")
    verify = sub.add_parser("verify", parents=[common], help="Offline hash and SVD policy verification")
    args = parser.parse_args(argv)
    try:
        safe_name(args.name)
        if args.action == "verify":
            cache = Path(args.cache_dir) if args.cache_dir else None
            base_dir = cache if cache else _default_cache()
            directory = base_dir / safe_name(args.name)
            result = verify_asset(directory)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        cache_dir = args.cache_dir or _default_cache()
        if args.from_local:
            if not args.license_file:
                raise ValueError("--from-local requires --license-file")
            result = fetch_local(args.name, args.from_local, args.files, args.license_file,
                                 args.spdx, cache_dir, origin_label=args.origin_label,
                                 archive_sha256=args.archive_sha256, commit=args.commit)
        elif args.git_repo:
            if not args.ref:
                raise ValueError("--git-repo requires --ref (tag or exact commit)")
            result = fetch_git(args.name, args.git_repo, args.files, args.ref, args.spdx, cache_dir,
                               license_file=args.license_file, license_path=args.license_path)
        else:
            if not args.ref:
                raise ValueError("--repo requires --ref (tag or exact commit)")
            result = fetch_http(args.name, args.repo, args.files, args.ref, args.spdx,
                                cache_dir, args.license_path)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"ASSET ERROR: {error}", file=sys.stderr)
        return 2


def _default_cache():
    return Path(__file__).resolve().parents[1] / ".local" / "assets"


if __name__ == "__main__":
    raise SystemExit(main())
