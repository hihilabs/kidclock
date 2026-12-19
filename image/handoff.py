#!/usr/bin/env python3
"""Hand the current commit to GitHub and, if VERSION is new, publish it as a release.

The release stays a draft until every file is uploaded, so a clock never sees one without its
bundle. Pushes are never forced: if GitHub has commits Forge doesn't, this stops.
"""
import base64, json, os, re, subprocess, sys, urllib.error, urllib.request
from pathlib import Path

REPO = "hihilabs/kidclock"
API = os.environ.get("HANDOFF_API", "https://api.github.com")        # overridable for testing
GIT = os.environ.get("HANDOFF_GIT", f"https://github.com/{REPO}.git")
TOKEN = os.environ.get("HANDOFF_TOKEN", "")
FORGE = os.environ.get("FORGE_GIT", "")            # this repo on Forge
FORGE_TOKEN = os.environ.get("FORGE_TOKEN", "")    # the job's own token


def call(method, url, data=None, ctype="application/json"):
    body = json.dumps(data).encode() if isinstance(data, dict) else data
    req = urllib.request.Request(url, data=body, method=method, headers={
        "Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
        "Content-Type": ctype, "User-Agent": "forge-handoff"})
    with urllib.request.urlopen(req, timeout=300) as r:
        out = r.read()
    return json.loads(out) if out else None


def push(url, token, *refs):
    # The token goes to git through the environment, not the command line.
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    env = dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"http.{url}.extraheader",
               GIT_CONFIG_VALUE_0=f"Authorization: Basic {auth}", GIT_TERMINAL_PROMPT="0")
    subprocess.run(["git", "push", url, *refs], check=True, env=env)


def main():
    if not (FORGE and FORGE_TOKEN):
        sys.exit("FORGE_GIT and FORGE_TOKEN are missing; the workflow sets them.")
    if not TOKEN:
        sys.exit("The KIDCLOCK_GITHUB_TOKEN secret is missing on this Forge repo.")
    version = Path("VERSION").read_text().strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        sys.exit(f"VERSION must look like 0.1.2, not {version!r}")
    tag = f"v{version}"
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()

    push(GIT, TOKEN, "HEAD:refs/heads/main")
    print(f"GitHub main is at {sha[:7]}")

    try:
        call("GET", f"{API}/repos/{REPO}/releases/tags/{tag}")
        print(f"{tag} is already released; nothing to publish.")
        return
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise

    subprocess.run(["image/bundle.sh", tag, "dist"], check=True)
    # Forge gets the tag first. A Forge push mirror deletes GitHub tags that Forge doesn't have, and
    # a release that loses its tag turns back into a draft, which the clocks can't see.
    push(FORGE, FORGE_TOKEN, f"{sha}:refs/tags/{tag}")
    rel = call("POST", f"{API}/repos/{REPO}/releases", {
        "tag_name": tag, "target_commitish": sha, "name": f"Kid clock {tag}",
        "draft": True, "generate_release_notes": True})
    try:
        upload = rel["upload_url"].split("{")[0]
        for f in (f"kidclock-app-{tag}.tar.gz", f"kidclock-app-{tag}.tar.gz.sha256"):
            call("POST", f"{upload}?name={f}", Path("dist", f).read_bytes(), "application/octet-stream")
        call("PATCH", f"{API}/repos/{REPO}/releases/{rel['id']}", {"draft": False, "make_latest": "true"})
    except Exception:
        call("DELETE", f"{API}/repos/{REPO}/releases/{rel['id']}")
        raise
    print(f"Released {tag}")


if __name__ == "__main__":
    main()
