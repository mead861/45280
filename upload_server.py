#!/usr/bin/env python3
"""Simple HTTP(S) file upload server for Linux."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import ssl
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

CHUNK_SIZE = 1024 * 1024
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]")


def sanitize_filename(raw_name: str) -> str:
    """Return a safe file name with no directory traversal."""
    normalized = unquote(raw_name).strip().replace("\\", "/")
    name_only = os.path.basename(normalized)
    cleaned = SAFE_FILENAME_RE.sub("_", name_only)
    return cleaned[:255]


def filename_from_content_disposition(value: str | None) -> str:
    """Extract filename from Content-Disposition if present."""
    if not value:
        return ""

    for segment in value.split(";"):
        part = segment.strip()
        if part.lower().startswith("filename*="):
            encoded = part.split("=", 1)[1].strip().strip('"')
            if "''" in encoded:
                encoded = encoded.split("''", 1)[1]
            return sanitize_filename(encoded)
        if part.lower().startswith("filename="):
            plain = part.split("=", 1)[1].strip().strip('"')
            return sanitize_filename(plain)
    return ""


def pick_output_path(upload_dir: Path, requested_name: str) -> Path:
    """Pick a non-conflicting destination path."""
    if requested_name:
        candidate = sanitize_filename(requested_name)
    else:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        candidate = f"upload-{ts}.bin"

    if not candidate:
        candidate = "upload.bin"

    path = upload_dir / candidate
    if not path.exists():
        return path

    stem = path.stem
    suffix = path.suffix
    index = 1
    while True:
        retry = upload_dir / f"{stem}-{index}{suffix}"
        if not retry.exists():
            return retry
        index += 1


class UploadHandler(BaseHTTPRequestHandler):
    server_version = "SimpleUploadServer/1.0"
    protocol_version = "HTTP/1.1"

    def send_json(self, status: HTTPStatus, payload: dict[str, object]) -> None:
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _requested_filename(self) -> str:
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        query_name = query.get("filename", [""])[0]

        return (
            sanitize_filename(self.headers.get("X-Filename", ""))
            or sanitize_filename(self.headers.get("X-File-Name", ""))
            or sanitize_filename(query_name)
            or filename_from_content_disposition(self.headers.get("Content-Disposition"))
        )

    def do_GET(self) -> None:  # noqa: N802 (BaseHTTPRequestHandler naming)
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self.send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "upload_dir": str(self.server.upload_dir),  # type: ignore[attr-defined]
                },
            )
            return

        self.send_json(
            HTTPStatus.OK,
            {
                "message": "Use POST /upload with a raw request body.",
                "example": "Invoke-WebRequest -Uri \"https://HOST/upload\" -Method POST -InFile \"C:\\file.bin\"",
            },
        )

    def do_POST(self) -> None:  # noqa: N802 (BaseHTTPRequestHandler naming)
        parsed = urlparse(self.path)
        if parsed.path != "/upload":
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Only POST /upload is supported."})
            return

        content_length_header = self.headers.get("Content-Length")
        if content_length_header is None:
            self.send_json(HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length header is required."})
            return

        try:
            content_length = int(content_length_header)
        except ValueError:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length header."})
            return

        if content_length < 0:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Content-Length cannot be negative."})
            return

        max_bytes = self.server.max_bytes  # type: ignore[attr-defined]
        if max_bytes is not None and content_length > max_bytes:
            self.send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": f"Upload too large. Max allowed is {max_bytes} bytes."},
            )
            return

        requested_name = self._requested_filename()
        destination = pick_output_path(self.server.upload_dir, requested_name)  # type: ignore[attr-defined]
        bytes_written = 0
        digest = hashlib.sha256()

        try:
            with destination.open("xb") as output:
                remaining = content_length
                while remaining > 0:
                    chunk = self.rfile.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    output.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
                    bytes_written += len(chunk)
        except FileExistsError:
            self.send_json(HTTPStatus.CONFLICT, {"error": "Destination file already exists."})
            return
        except OSError as exc:
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Failed to write file: {exc}"})
            return

        if bytes_written != content_length:
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                pass
            self.send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"Incomplete upload: expected {content_length}, received {bytes_written} bytes."},
            )
            return

        self.send_json(
            HTTPStatus.CREATED,
            {
                "message": "Upload successful.",
                "filename": destination.name,
                "bytes_received": bytes_written,
                "sha256": digest.hexdigest(),
                "saved_to": str(destination),
            },
        )

    def log_message(self, format_str: str, *args: object) -> None:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        print(f"[{now}] {self.address_string()} {format_str % args}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Simple HTTP(S) upload server.")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8080, help="Bind port (default: 8080)")
    parser.add_argument(
        "--upload-dir",
        default="./uploads",
        help="Directory to store uploaded files (default: ./uploads)",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=0,
        help="Maximum upload size in bytes. 0 means unlimited (default: 0).",
    )
    parser.add_argument("--certfile", default=None, help="PEM certificate file for HTTPS.")
    parser.add_argument("--keyfile", default=None, help="PEM private key file for HTTPS.")
    args = parser.parse_args()

    if (args.certfile and not args.keyfile) or (args.keyfile and not args.certfile):
        parser.error("Both --certfile and --keyfile are required to enable HTTPS.")

    return args


def main() -> None:
    args = parse_args()
    upload_dir = Path(args.upload_dir).resolve()
    upload_dir.mkdir(parents=True, exist_ok=True)

    server = ThreadingHTTPServer((args.host, args.port), UploadHandler)
    server.upload_dir = upload_dir
    server.max_bytes = args.max_bytes if args.max_bytes > 0 else None

    protocol = "http"
    if args.certfile and args.keyfile:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certfile=args.certfile, keyfile=args.keyfile)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        protocol = "https"

    print(f"Listening on {protocol}://{args.host}:{args.port}")
    print(f"Saving uploads to: {upload_dir}")
    print("Upload endpoint: POST /upload")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
