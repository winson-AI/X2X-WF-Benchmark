"""Computer Use 宿主的一次性本机回传通道，不自动操控浏览器或命令行。"""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import mimetypes
from pathlib import Path
import secrets
import struct
import sys
import time
from urllib.parse import parse_qs, quote

import case_quality
from governance import same, strict_json
from migration_geometry import matches_viewport
from image_evidence import image_format


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def preview_files(root, preview):
    paths = preview["files"]
    require(isinstance(paths, list) and preview["entry"] in paths, "preview entry not listed")
    result = {}
    for name in paths:
        path = Path(name)
        require(name == path.as_posix() and not path.is_absolute() and ".." not in path.parts
                and (root / path).resolve() == root / path, "unsafe preview path")
        result[name] = root / path
    return result


def collect(payload, job, files, dest):
    require(payload["job"] == job["job"] and payload["id"] == job["id"], "stale browser evidence")
    if "domKnowledge" in job:
        require(payload.get("domKnowledgeSha256") == job["domKnowledge"]["sha256"], "wrong DOM knowledge receipt")
    case_quality.completed(payload)
    require(matches_viewport(payload["viewport"], job["viewport"]) and payload["stable"] is True, "unstable browser state")
    require("runtimeSession" not in payload, "unexpected embedded session")
    require(isinstance(payload["observations"], dict), "invalid browser observations")
    values = dict(payload["observations"])

    def measured(key, value):
        require(key not in values or same(values[key], value), "conflicting browser " + key)
        values[key] = value

    collection = job.get("collection", {})
    raw_viewport = job["viewport"]
    if collection.get("captureSpace"):
        raw_viewport = payload["captureSpace"]["rawViewport"]
    fields = {"before": "screenshot", "after": "after"}
    if collection.get("actionChecks"):
        for i in range(1, len(collection["actionChecks"])):
            fields["step-" + str(i)] = None
    for field, channel in fields.items():
        data = base64.b64decode(payload["frames"][field], validate=True)
        ext = image_format(data, raw_viewport)
        name = f"{field}.{ext}"
        (dest / name).write_bytes(data)
        if channel:
            measured(channel, name)
        dom = payload["dom"][field]
        require(isinstance(dom, str) and dom.strip(), "empty DOM")
        (dest / (field + ".html")).write_text(dom, encoding="utf-8")
    assets = payload.get("assets", {})
    if "resources" in job["channels"]:
        require(assets and all(name in files for name in assets.values()), "unverified resource")
        measured("resources", {k: hashlib.sha256(files[name].read_bytes()).hexdigest()
                               for k, name in assets.items()})
    extra = {key: payload[key] for key in ("runId", "caseId", "side", "verificationId", "domKnowledgeSha256", "domCapture",
                                          "executionAdapter", "captureSpace",
                                          "fieldContext", "beforeTree", "afterTree",
                                          "fieldValues", "actionTrace", "triggered", "triggerEvidence",
                                          "inputSha256", "buildContext", "buildSha256",
                                          "actionEvidence", "observationRefs", "captureSession")
             if key in payload}
    if "video" in job.get("channels", []):
        video = base64.b64decode(payload["videoBase64"], validate=True)
        require(video, "empty browser recording")
        measured("video", "capture.video")
        (dest / values["video"]).write_bytes(video)
    if collection.get("visualFrames"):
        require("video" in job.get("channels", []), "timed frames need a recording")
        extra["visualFrames"] = []
        require(isinstance(payload["visualFrames"], list)
                and len(payload["visualFrames"]) == len(collection["visualFrames"]), "missing browser frames")
        video_sha = hashlib.sha256(video).hexdigest()
        for i, frame in enumerate(payload["visualFrames"]):
            require(isinstance(frame, dict), "invalid browser frame")
            record = dict(frame)
            image = base64.b64decode(record.pop("imageBase64"), validate=True)
            name = f"visual-{i}." + image_format(image, raw_viewport)
            require("image" not in record and record["videoSha256"] == video_sha,
                    "mismatched recording")
            (dest / name).write_bytes(image)
            record["image"] = dict(path=name, sha256=hashlib.sha256(image).hexdigest())
            extra["visualFrames"].append(record)
    if "evidenceContext" in job and "behaviorEvidence" in payload:
        extra["behaviorEvidence"] = payload["behaviorEvidence"]
    return dict(ok=True, id=job["id"], consumedInput=payload["consumedInput"],
                actions=payload["actions"], viewport=job["viewport"], stable=True,
                **extra,
                observations=values, evidence={"provider":"computer-use", "job":job["job"],
                                               "side":job["side"], "entry":job["entry"]})


def capture(request, timeout):
    side = request["role"].split(".")[0]
    preview = request["ends"][side]["preview"]
    files = preview_files(Path(request[side]), preview)
    require(all(p.is_file() for p in files.values()), "missing preview file")
    dest, case = Path(request["output"]), request["case"]
    token = secrets.token_urlsafe(24)
    receipt = "/capture/" + secrets.token_urlsafe(24)
    routes = {"/" + token + "/" + quote(k): v for k, v in files.items()}
    job = dict(job=secrets.token_hex(16), side=side, entry=preview["entry"], id=case["id"],
               actions=case["actions"], channels=case["channels"], viewport=request["policy"]["viewport"])
    for field in ("domKnowledge", "executionAdapter"):
        if field in request:
            job[field] = request[field]
    if "evidenceContext" in request:
        job.update(evidenceContext=request["evidenceContext"], collection=request["collection"])
    (dest / "job.json").write_text(json.dumps(job, ensure_ascii=False))
    form = (f'<!doctype html><title>X2X</title><h1>X2X {side} capture</h1>'
            '<form method="post"><label>Browser evidence<textarea name="payload"></textarea></label>'
            '<button>Submit evidence</button></form>').encode()
    box = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # no capability URLs in persistent logs

        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def reply(self, status, body=b"", mime="text/plain", preview_page=False):
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer" if preview_page else "same-origin")
            rules = ("script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                     "img-src 'self' data:; font-src 'self'; form-action 'none'" if preview_page
                     else "form-action 'self'")
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; " + rules)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != address:
                return self.reply(403)
            if self.path == receipt:
                return self.reply(200, form, "text/html")
            if self.path not in routes:
                return self.reply(404)
            path = routes[self.path]
            mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            return self.reply(200, path.read_bytes(), mime, True)

        def do_POST(self):
            if self.path != receipt or self.headers.get("Host") != address or self.headers.get("Origin") != origin:
                print("Rejected browser submission: invalid path, host or origin", file=sys.stderr, flush=True)
                return self.reply(403)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                require(0 < size <= 16 * 1024 * 1024, "invalid form size")
                fields = parse_qs(self.rfile.read(size).decode(), max_num_fields=1)
                payload = strict_json(fields["payload"][0])
                box["result"] = collect(payload, job, files, dest)
            except (KeyError, ValueError, TypeError, AttributeError, IndexError, OSError, struct.error) as exc:
                box["error"] = str(exc)
                return self.reply(400, b"Evidence rejected")
            return self.reply(200, b"Evidence received")

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        address = "127.0.0.1:" + str(server.server_port)
        origin = "http://" + address
        notice = dict(job, preview=origin + "/" + token + "/" + quote(job["entry"]), form=origin + receipt)
        print("X2X_BROWSER_REQUEST " + json.dumps(notice, ensure_ascii=False), file=sys.stderr, flush=True)
        deadline = time.monotonic() + timeout
        while not box:
            remaining = deadline - time.monotonic()
            require(remaining > 0, "Computer Use host timed out: no browser evidence")
            server.timeout = min(remaining, 1)
            server.handle_request()
    if "error" in box:
        raise ValueError("invalid browser evidence: " + box["error"])
    return box["result"]
