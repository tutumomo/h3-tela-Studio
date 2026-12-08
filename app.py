"""h3-tela-Studio (Linux / Windows): a local web UI around `tela serve` / `tela render` / `tela refmod`."""
import argparse
import base64
import ctypes
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

HERE = Path(__file__).resolve().parent
IS_WIN = os.name == "nt"


def load_dotenv(path):
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_dotenv(HERE / ".env")


def find_tela():
    if os.environ.get("TELA_BIN"):
        return os.environ["TELA_BIN"]
    found = shutil.which("tela") or (shutil.which("tela.exe") if IS_WIN else None)
    if found:
        return found
    if IS_WIN:
        local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
        for cand in (local / "tela/bin/tela.exe", local / "tela/tela.exe"):
            if cand.is_file():
                return str(cand)
        return "tela.exe"
    local_bin = Path.home() / ".local/bin/tela"
    return str(local_bin) if local_bin.is_file() else "tela"


WORK = Path(os.environ.get("STUDIO_WORK", Path.home() / ".tela-studio"))
UPLOADS = WORK / "uploads"
OUT = Path(os.environ.get("TELA_OUTPUT_DIR", Path.home() / "tela-output"))
SERVE_PORT = int(os.environ.get("STUDIO_SERVE_PORT", "8765"))
TELA = find_tela()
def _build_model_roots():
    roots = [Path(os.environ.get("TELA_MODELS", Path.home() / ".tela/models"))]
    comfy = os.environ.get("COMFYUI_MODELS", str(Path.home() / "ComfyUI/models"))
    if comfy and comfy.lower() not in ("off", "none"):
        roots.append(Path(comfy))
    return roots


MODEL_ROOTS = _build_model_roots()
EXTRA_CKPT_DIRS = [
    Path(p) for p in os.environ.get("STUDIO_EXTRA_CKPT_DIRS", "").split(os.pathsep) if p.strip()
]
CKPT_PATHS = {}  # checkpoint name -> absolute path, for files outside the tela model roots
H3_NAME = re.compile(r"h3|viggle", re.I)
STATUS = json.loads((HERE / "ckpt_status.json").read_text(encoding="utf-8")) if (HERE / "ckpt_status.json").exists() else {}
for d in (WORK, UPLOADS, OUT):
    d.mkdir(parents=True, exist_ok=True)

NOPROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
QUALITY = {  # sampler, steps, cfg, crf
    "fast": ("lcm", 5, 1.0, 18),
    "standard": ("euler", 12, 3.0, 14),
    "high": ("euler", 20, 3.0, 12),
}
AUDIO_EXT = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".aac"}


def http(method, path, payload=None, timeout=600, raw=False):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"http://127.0.0.1:{SERVE_PORT}{path}",
        method=method,
        data=data,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with NOPROXY.open(req, timeout=timeout) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"tela HTTP {e.code}: {e.read().decode(errors='replace')}") from e
    return body if raw else json.loads(body or b"{}")


def mem_available_mb():
    if IS_WIN:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return int(stat.ullAvailPhys // (1024 * 1024))
        return 0
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    return 0


def _popen_kwargs(new_group=True):
    if IS_WIN:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if new_group:
            flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        return {"creationflags": flags} if flags else {}
    return {"start_new_session": new_group}


def _kill_proc(proc):
    if proc is None or proc.poll() is not None:
        return
    if IS_WIN:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            **_popen_kwargs(new_group=False),
        )
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
        return
    os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)


def align_frames(seconds):
    k = max(0, round((seconds * 24 - 5) / 17))
    return 17 * k + 5


def align32(v):
    return max(32, int(round(int(v) / 32)) * 32)


class Serve:
    def __init__(self):
        self.proc = None
        self.key = None
        self.lock = threading.Lock()

    def health(self):
        try:
            return http("GET", "/health", timeout=2)
        except Exception:
            return None

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def ensure(self, checkpoint, quant=(), lora="", say=lambda m: None):
        key = (checkpoint, tuple(quant), lora)
        with self.lock:
            if self.alive() and self.key == key and self.health():
                return
            self._stop()
            cmd = [TELA, "serve", "--checkpoint", checkpoint, "--listen", f"127.0.0.1:{SERVE_PORT}"]
            for q in quant:
                cmd += ["--quant", q]
            if lora:
                cmd += ["--lora", lora]
            env = dict(os.environ, H3_HOST_PIN_LIMIT_MB=str(max(2048, mem_available_mb() - 4096)))
            say(f"啟動 tela serve：{checkpoint}")
            with open(WORK / "serve.log", "ab") as log:
                self.proc = subprocess.Popen(cmd, stdout=log, stderr=log, env=env, **_popen_kwargs())
            self.key = key
            deadline = time.time() + 900
            while time.time() < deadline:
                if self.proc.poll() is not None:
                    tail = (WORK / "serve.log").read_text(encoding="utf-8", errors="replace")[-1500:]
                    self.proc = None
                    raise RuntimeError(f"tela serve 啟動失敗：\n{tail}")
                if self.health():
                    say("tela serve 就緒")
                    return
                time.sleep(1)
            self._stop()
            raise RuntimeError("tela serve 啟動逾時")

    def _stop(self):
        if self.alive():
            _kill_proc(self.proc)
        self.proc, self.key = None, None

    def stop(self):
        with self.lock:
            self._stop()


serve = Serve()
jobs = {}
gpu_lock = threading.Lock()


class Cancelled(Exception):
    pass


def new_job(kind):
    job = {
        "id": uuid.uuid4().hex[:10],
        "kind": kind,
        "status": "queued",
        "progress": 0.0,
        "message": "排隊中",
        "output": None,
        "error": None,
        "created": time.time(),
        "elapsed": 0.0,
        "cancel": False,
        "proc": None,
    }
    jobs[job["id"]] = job
    return job


def public(job):
    return {k: v for k, v in job.items() if k not in ("proc", "cancel")}


def run_job(job, fn):
    def worker():
        with gpu_lock:
            if job["cancel"]:
                job["status"], job["message"] = "cancelled", "已取消"
                return
            job["status"], job["message"] = "running", "開始"
            t0 = time.time()
            ticker = threading.Thread(target=lambda: tick(job, t0), daemon=True)
            ticker.start()
            try:
                fn(job)
                job["status"], job["progress"], job["message"] = "done", 100.0, "完成"
            except Cancelled:
                job["status"], job["message"] = "cancelled", "已取消"
            except Exception as e:
                if job["cancel"]:
                    job["status"], job["message"] = "cancelled", "已取消"
                else:
                    job["status"], job["error"], job["message"] = "failed", str(e), "失敗"
            job["elapsed"] = time.time() - t0

    threading.Thread(target=worker, daemon=True).start()


def tick(job, t0):
    while job["status"] == "running":
        job["elapsed"] = time.time() - t0
        time.sleep(0.5)


def say(job):
    def _say(msg):
        job["message"] = msg
    return _say


def out_name(prefix, ext, seed):
    stamp = time.strftime("%Y%m%d_%H%M%S")
    seed = "rand" if int(seed) < 0 else seed
    p = OUT / f"{prefix}_{stamp}_{seed}.{ext}"
    n = 1
    while p.exists():
        p = OUT / f"{prefix}_{stamp}_{seed}_{n}.{ext}"
        n += 1
    return p


def ref_spec(path, size):
    ext = Path(path).suffix.lower()
    if size and ext not in AUDIO_EXT:
        return f"{path}:{size}"
    return path


def quant_args(checkpoint):
    return []  # tela picks w4a8 / nvfp4 / int8 from the checkpoint itself


def apply_quality(p):
    sampler, steps, cfg, crf = QUALITY.get(p.get("quality", "fast"), QUALITY["fast"])
    return (
        p.get("sampler") or sampler,
        int(p.get("steps") or steps),
        float(p["cfg"]) if p.get("cfg") not in (None, "") else cfg,
        int(p.get("crf") or crf),
    )


def run_cli(job, cmd):
    """Run a tela CLI command with the warm server released first, tracking the last output line."""
    serve.stop()
    job["message"] = "執行 tela CLI"
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, NO_COLOR="1"),
        **_popen_kwargs(),
    )
    job["proc"] = proc
    tail = []
    for line in proc.stdout:
        line = line.strip()
        if not line:
            continue
        tail = (tail + [line])[-30:]
        job["message"] = line[:160]
        m = re.search(r"(\d{1,3})\s*%", line)
        if m:
            job["progress"] = min(99.0, float(m.group(1)))
    proc.wait()
    job["proc"] = None
    if job["cancel"]:
        raise Cancelled()
    if proc.returncode != 0:
        raise RuntimeError("\n".join(tail[-12:]) or f"tela 結束碼 {proc.returncode}")


def video_job(p):
    job = new_job("video")

    def fn(job):
        sampler, steps, cfg, crf = apply_quality(p)
        frames = align_frames(float(p.get("seconds") or 3)) if not p.get("frames") else int(p["frames"])
        seed = int(p.get("seed", -1))
        refs = [ref_spec(r, p.get("refsize", "")) for r in p.get("refs", [])]
        options = [f"refmod={r['name']}:{r.get('strength', 1.0)}" for r in p.get("refmods", [])]
        payload = {
            "prompt": p["prompt"],
            "size": f"{align32(p['width'])}x{align32(p['height'])}",
            "frames": frames,
            "seed": seed,
            "steps": steps,
            "cfg": cfg,
            "sampler": sampler,
            "audio": p.get("audio", "generate"),
            "crf": crf,
            "options": options,
        }
        if p.get("prompt_neg"):
            payload["prompt_neg"] = p["prompt_neg"]
        if refs:
            payload["refs"] = refs
        if p.get("first_frame"):
            payload["first_frame"] = p["first_frame"]
        if p.get("last_frame"):
            payload["last_frame"] = p["last_frame"]
        if p.get("ref_cache") and p["ref_cache"] != "off":
            payload["ref_cache"] = p["ref_cache"]
        if p.get("vram_budget") and p["vram_budget"] != "auto":
            payload["vram_budget"] = p["vram_budget"]
        serve.ensure(ckpt(p["checkpoint"]), quant_args(p["checkpoint"]), p.get("lora", ""), say(job))
        if job["cancel"]:
            raise Cancelled()
        job["message"] = f"送出任務（{frames} 幀）"
        v = http("POST", "/v1/videos", payload)
        vid = v["id"]
        while True:
            if job["cancel"]:
                serve.stop()
                raise Cancelled()
            v = http("GET", f"/v1/videos/{vid}", timeout=30)
            job["progress"] = float(v.get("progress") or 0)
            job["message"] = f"生成中 {job['progress']:.0f}%"
            if v.get("status") == "completed":
                break
            if v.get("status") == "failed":
                msg = (v.get("error") or {}).get("message", "unknown error")
                try:
                    http("DELETE", f"/v1/videos/{vid}", timeout=10)
                except Exception:
                    pass
                raise RuntimeError(msg)
            time.sleep(0.5)
        dest = out_name("video", "mp4", seed)
        dest.write_bytes(http("GET", f"/v1/videos/{vid}/content", raw=True))
        http("DELETE", f"/v1/videos/{vid}", timeout=10)
        job["output"] = dest.name
        job["meta"] = {"frames": frames, "seconds": round(frames / 24, 2)}

    run_job(job, fn)
    return job


def image_job(p):
    job = new_job("image")

    def fn(job):
        sampler, steps, cfg, _ = apply_quality(p)
        seed = int(p.get("seed", -1))
        payload = {
            "prompt": p["prompt"],
            "size": f"{align32(p['width'])}x{align32(p['height'])}",
            "seed": seed,
            "steps": steps,
            "cfg": cfg,
            "sampler": sampler,
            "response_format": "b64_json",
        }
        if p.get("prompt_neg"):
            payload["prompt_neg"] = p["prompt_neg"]
        refs = [ref_spec(r, p.get("refsize", "")) for r in p.get("refs", [])]
        path = "/v1/images/generations"
        if refs:
            payload["refs"] = refs
            path = "/v1/images/edits"
        serve.ensure(ckpt(p["checkpoint"]), quant_args(p["checkpoint"]), p.get("lora", ""), say(job))
        if job["cancel"]:
            raise Cancelled()
        job["message"] = "生圖中（同步，無百分比）"
        r = http("POST", path, payload)
        dest = out_name("image", "png", seed)
        dest.write_bytes(base64.b64decode(r["data"][0]["b64_json"]))
        job["output"] = dest.name

    run_job(job, fn)
    return job


def inpaint_job(p):
    job = new_job("inpaint")

    def fn(job):
        sampler, steps, cfg, _ = apply_quality(p)
        seed = int(p.get("seed", -1))
        dest = out_name("inpaint", "png", seed)
        mask = p["mask"] + (f":feather={int(p['feather'])}" if int(p.get("feather", 0)) else "")
        cmd = [
            TELA, "render", "--checkpoint", ckpt(p["checkpoint"]), "--canvas", p["canvas"], "--mask", mask,
            "--denoise", str(p.get("denoise", 0.85)), "--prompt", p["prompt"], "--seed", str(seed),
            "--sampler", sampler, "--steps", str(steps), "--cfg", str(cfg),
            "--diff-diffusion", "on" if p.get("diff_diffusion", True) else "off",
            "--preview", "off", "-o", str(dest),
        ]
        if p.get("facefix"):
            cmd.append("--facefix")
        if p.get("prompt_neg"):
            cmd += ["--prompt-neg", p["prompt_neg"]]
        run_cli(job, cmd)
        job["output"] = dest.name

    run_job(job, fn)
    return job


def board_job(p):
    job = new_job("board")

    def fn(job):
        sampler, steps, cfg, crf = apply_quality(p)
        seed = int(p.get("seed", 1))
        shots = []
        for i, s in enumerate(p["shots"]):
            shot = {"prompt": s["prompt"], "frames": align_frames(float(s.get("seconds") or 2))}
            if s.get("refs"):
                shot["ref"] = [ref_spec(r, p.get("refsize", "")) for r in s["refs"]]
            if s.get("first_frame"):
                shot["first_frame"] = s["first_frame"]
            elif i > 0 and s.get("chain", True):
                shot["first_frame"] = "prev"
            if s.get("refmod"):
                shot["refmod"] = s["refmod"]
            shots.append(shot)
        sb = WORK / f"storyboard_{job['id']}.json"
        sb.write_text(json.dumps(shots, ensure_ascii=False, indent=2), encoding="utf-8")
        dest = out_name("board", "mp4", seed)
        cmd = [
            TELA, "render", "--checkpoint", ckpt(p["checkpoint"]), "--shots", f"@{sb}",
            "--prompt", shots[0]["prompt"], "--size", f"{align32(p['width'])}x{align32(p['height'])}",
            "--seed", str(seed), "--sampler", sampler, "--steps", str(steps), "--cfg", str(cfg),
            "--audio", p.get("audio", "generate"), "--crf", str(crf), "--preview", "off", "-o", str(dest),
        ]
        run_cli(job, cmd)
        job["output"] = dest.name

    run_job(job, fn)
    return job


def refmod_job(p):
    job = new_job("refmod")

    def fn(job):
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", p["name"]) or "refmod"
        cmd = [TELA, "refmod", "-o", name, "--name", p.get("label") or name]
        for r in p["refs"]:
            cmd += ["--ref", r]
        run_cli(job, cmd)
        job["output"] = None
        job["message"] = f"RefMod 已建立：{name}"

    run_job(job, fn)
    return job


def scan_models():
    def scan(sub, extra=()):
        seen = {}
        for root in MODEL_ROOTS:
            d = root / sub
            if d.is_dir():
                for f in sorted(d.glob("*.safetensors")):
                    if sub == "diffusion_models" and not H3_NAME.search(f.name):
                        continue
                    seen.setdefault(f.name, round(f.stat().st_size / 1e9, 1))
        for d in extra:
            if d.is_dir():
                for f in sorted(d.glob("*.safetensors")):
                    if H3_NAME.search(f.name) and f.name not in seen:
                        seen[f.name] = round(f.stat().st_size / 1e9, 1)
                        CKPT_PATHS[f.name] = str(f)
        return [
            {"name": n, "gb": s, **({"status": STATUS[n]} if n in STATUS else {})}
            for n, s in sorted(seen.items(), key=lambda kv: kv[0].lower())
        ]

    return {"checkpoints": scan("diffusion_models", EXTRA_CKPT_DIRS), "loras": scan("loras"), "refmods": scan("refmods")}


def ckpt(name):
    if not CKPT_PATHS:
        scan_models()
    return CKPT_PATHS.get(name, name)


app = FastAPI(title="h3-tela-Studio")
app.mount("/outputs", StaticFiles(directory=OUT), name="outputs")
app.mount("/uploads", StaticFiles(directory=UPLOADS), name="uploads")


@app.get("/", response_class=HTMLResponse)
def index():
    return (HERE / "index.html").read_text(encoding="utf-8")


@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...)):
    saved = []
    for f in files:
        raw_name = (f.filename or "file").replace("\\", "/").split("/")[-1]
        dest = UPLOADS / f"{uuid.uuid4().hex[:8]}_{raw_name}"
        dest.write_bytes(await f.read())
        saved.append({"path": str(dest), "name": raw_name, "url": f"/uploads/{dest.name}"})
    return saved


@app.get("/api/env")
def env():
    try:
        doctor = json.loads(
            subprocess.run(
                [TELA, "doctor", "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                **_popen_kwargs(new_group=False),
            ).stdout
        )
    except Exception as e:
        doctor = {"error": str(e)}
    try:
        ver = subprocess.run(
            [TELA, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_popen_kwargs(new_group=False),
        ).stdout.strip()
    except Exception as e:
        ver = f"tela error: {e}"
    return {
        "os": f"{platform.system()} {platform.machine()}",
        "tela_bin": TELA,
        "output_dir": str(OUT),
        "model_roots": [str(r) for r in MODEL_ROOTS],
        "extra_ckpt_dirs": [str(d) for d in EXTRA_CKPT_DIRS],
        "version": ver,
        "doctor": doctor,
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "models": scan_models(),
    }


@app.get("/api/status")
def status():
    return {
        "os": platform.system(),
        "serve": serve.health(),
        "serve_checkpoint": Path(serve.key[0]).name if serve.key else None,
        "mem_available_mb": mem_available_mb(),
        "active": [public(j) for j in jobs.values() if j["status"] in ("queued", "running")],
    }


@app.get("/api/models")
def models():
    return scan_models()


@app.post("/api/video")
def api_video(p: dict):
    return public(video_job(p))


@app.post("/api/image")
def api_image(p: dict):
    return public(image_job(p))


@app.post("/api/inpaint")
def api_inpaint(p: dict):
    return public(inpaint_job(p))


@app.post("/api/board")
def api_board(p: dict):
    return public(board_job(p))


@app.post("/api/refmod")
def api_refmod(p: dict):
    return public(refmod_job(p))


@app.get("/api/jobs")
def list_jobs():
    return sorted((public(j) for j in jobs.values()), key=lambda j: -j["created"])[:50]


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404)
    return public(jobs[job_id])


@app.post("/api/jobs/{job_id}/cancel")
def cancel(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404)
    if job["status"] not in ("queued", "running"):
        return public(job)
    job["cancel"] = True
    if job["status"] == "queued":
        job["status"], job["message"] = "cancelled", "已取消"
        return public(job)
    if job["proc"] is not None:
        _kill_proc(job["proc"])
    else:
        serve.stop()  # tela cannot cancel a running request; dropping the server is the only way
    return public(job)


@app.post("/api/serve/free")
def serve_free():
    if not serve.health():
        raise HTTPException(409, "tela serve 尚未啟動")
    http("POST", "/free")
    return {"ok": True}


@app.post("/api/serve/stop")
def serve_stop():
    serve.stop()
    return {"ok": True}


@app.get("/api/outputs")
def outputs():
    files = sorted(OUT.glob("*.*"), key=lambda f: -f.stat().st_mtime)[:60]
    return [
        {"name": f.name, "url": f"/outputs/{f.name}"}
        for f in files
        if f.suffix.lower() in (".mp4", ".png", ".jpg", ".webp")
    ]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("HOST") or "127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT") or "7870"))
    a = ap.parse_args()
    print(f"tela-Studio starting on http://{a.host}:{a.port}", flush=True)
    try:
        uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
    finally:
        serve.stop()
