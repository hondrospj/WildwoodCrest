"""Validate Crest's incremental caches and preserve the existing Pages interface."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from urllib.request import Request, urlopen

REPO = "hondrospj/WildwoodCrest"
SITE = "https://hondrospj.github.io/WildwoodCrest/"
BRANCH = "shorelysafe-static"
PEAKS = "data/peaks_navd88.json"
META = "data/petss_meta.json"
FORECAST = "data/petss_forecast.json"
PATHS = [PEAKS, META, FORECAST, "data/petss_forecast.csv", "data/petss_station_debug.txt"]


def git(*args, **env):
    return subprocess.check_output(["git", *args], env={**os.environ, **env}).decode().strip()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def stamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(dt.tzinfo is not None, "Missing timezone")
    return dt.timestamp()


def validate():
    peaks, meta, rows = (json.loads(Path(path).read_bytes()) for path in (PEAKS, META, FORECAST))
    now = datetime.now(timezone.utc).timestamp()
    issue, latest = stamp(meta["model_time_utc"]), stamp(peaks["lastProcessedISO"])
    require((peaks["site"], peaks["parameterCd"], peaks["datum"]) == ("01411390", "72279", "NAVD88"),
            "Wrong USGS gauge, parameter or datum")
    require(0 <= now - latest <= 12 * 3600 and 0 <= now - stamp(peaks["events"][-1]["t"]) <= 24 * 3600,
            "USGS observations or high tides are stale")
    require((meta["stid"], meta["datum"], meta["forecast_product"], meta["forecast_statistic"]) ==
            ("8535901", "MLLW", "TWL", "ensemble_mean"), "Wrong PETSS source")
    require(0 <= now - issue <= 24 * 3600 and stamp(meta["valid_through_utc"]) >= now + 72 * 3600,
            "Missing current PETSS coverage")
    times = [stamp(row["t"]) for row in rows]
    require(len(rows) == meta["n_points"] and issue in times and times[-1] == stamp(meta["valid_through_utc"])
            and all(b - a == 3600 for a, b in zip(times, times[1:]))
            and all(r["twl"] == r["source_twl_mean"] and abs(r["twl"]) < 100 for r in rows),
            "Incomplete or adjusted PETSS mean")
    for ref in ("HEAD", "origin/" + BRANCH):
        old = json.loads(git("show", f"{ref}:{PEAKS}"))
        old_meta = json.loads(git("show", f"{ref}:{META}"))
        require(latest >= stamp(old["lastProcessedISO"]) and issue >= stamp(old_meta["model_time_utc"]),
                f"Refusing to roll back {ref} observations or forecast")
        require(len(peaks["events"]) >= len(old["events"]) and peaks["thresholdsNAVD88"] == old["thresholdsNAVD88"]
                and peaks["provenance"] == old["provenance"], "Archive loss or calibration change")
        require([e for e in peaks["events"] if e.get("officialCrestOverride")] ==
                [e for e in old["events"] if e.get("officialCrestOverride")], "Official crests changed")
    print("Validated", peaks["lastProcessedISO"], meta["model_time_utc"], meta["valid_through_utc"])


def overlay(parent):
    # Work from each branch's own tree, never from a checkout of the other UI.
    with tempfile.TemporaryDirectory() as tmp:
        index = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        git("read-tree", parent, **index)
        git("add", "-u", "--", *PATHS, **index)
        tree = git("write-tree", **index)
    changes = git("diff", "--name-status", parent, tree).splitlines()
    require(all(row in {"M\t" + path for path in PATHS} for row in changes), "Unexpected release files")
    for path in PATHS:
        require(git("rev-parse", f"{tree}:{path}") == git("hash-object", path), "Missing cache " + path)
    if not changes:
        return parent
    return git("commit-tree", tree, "-p", parent, "-m", "Refresh Wildwood Crest dashboard observations and NOAA data")


def publish():
    require(os.environ["GITHUB_REPOSITORY"] == REPO and os.environ["GITHUB_REF"] == "refs/heads/main",
            "Unexpected repository or branch")
    api = ["gh", "api", f"repos/{REPO}/pages"]
    settings = json.loads(subprocess.check_output(api))
    require(settings["source"] == {"branch": BRANCH, "path": "/"} and settings["build_type"] == "legacy"
            and settings["html_url"] == SITE, "Unexpected Pages configuration")
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    source = overlay(git("rev-parse", "HEAD"))
    static = overlay(git("rev-parse", "origin/" + BRANCH))
    git("push", "--atomic", "origin", source + ":refs/heads/main", static + ":refs/heads/" + BRANCH)
    # A token-authenticated push does not automatically rebuild branch-based Pages.
    subprocess.run(["gh", "api", "--method", "POST", f"repos/{REPO}/pages/builds"], check=True)
    expected = {path: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in PATHS}
    deadline = time.monotonic() + 360
    while expected and time.monotonic() < deadline:
        for path, digest in list(expected.items()):
            req = Request(SITE + path + "?verify=" + str(time.time_ns()), headers={"Cache-Control": "no-cache"})
            try:
                with urlopen(req, timeout=20) as response:
                    if hashlib.sha256(response.read()).hexdigest() == digest:
                        del expected[path]
            except OSError as error:
                print("Waiting for Pages", path, error)
        if expected:
            time.sleep(10)
    require(not expected, "Pages data did not match: " + ", ".join(expected))
    print("Verified live data for", static, SITE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    validate()
    if args.publish:
        publish()
