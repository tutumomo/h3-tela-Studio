"""Probe which checkpoints load and render in tela: one 5-frame clip per checkpoint, via the Studio API."""
import argparse
import json
import time
import urllib.request

NOPROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(api, path, payload=None):
    req = urllib.request.Request(
        api + path,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    with NOPROXY.open(req, timeout=60) as r:
        return json.load(r)


def probe(api, name, ref):
    t0 = time.time()
    payload = {
        "checkpoint": name,
        "prompt": "The <Picture 1> subject sits on a wooden table, camera slowly pushes in" if ref else "A red apple on a wooden table, studio lighting",
        "width": 512,
        "height": 512,
        "seconds": 0.2,
        "seed": 1,
        "quality": "fast",
        "audio": "none",
    }
    if ref:
        payload["refs"] = [ref]
    job = call(api, "/api/video", payload)
    while time.time() - t0 < 900:
        j = call(api, f"/api/jobs/{job['id']}")
        if j["status"] in ("done", "failed", "cancelled"):
            return j["status"], round(time.time() - t0), (j.get("error") or "")[-300:].replace("\n", " | "), j.get("output")
        time.sleep(5)
    call(api, f"/api/jobs/{job['id']}/cancel", {})
    return "timeout", 900, "", None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:7870")
    ap.add_argument("--ref", default="", help="Optional reference image path for Ref2VA probing")
    ap.add_argument("checkpoints", nargs="+")
    args = ap.parse_args()
    for name in args.checkpoints:
        status, secs, err, out = probe(args.api.rstrip("/"), name, args.ref)
        print(f"{status:9} {secs:4}s  {name}  {out or ''} {err}", flush=True)


if __name__ == "__main__":
    main()
