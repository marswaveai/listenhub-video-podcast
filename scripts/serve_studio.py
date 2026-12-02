#!/usr/bin/env python3
"""Zero-dependency static server with full HTTP Range (206 Partial Content) support
so HTML5 <audio> and <video> scrubbing/seeking works instantaneously in Chrome/Safari."""
import mimetypes
import os
import re
import sys
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")


class RangeRequestHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def send_head(self):
        path = self.translate_path(self.path)
        if os.path.isdir(path):
            return super().send_head()
        ctype = self.guess_type(path)
        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None

        fs = os.fstat(f.fileno())
        file_len = fs.st_size
        range_header = self.headers.get("Range")

        if range_header:
            m = RANGE_RE.match(range_header.strip())
            if m:
                start_s, end_s = m.group(1), m.group(2)
                if start_s == "" and end_s:
                    length = int(end_s)
                    start = max(0, file_len - length)
                    end = file_len - 1
                else:
                    start = int(start_s) if start_s else 0
                    end = int(end_s) if end_s else file_len - 1
                end = min(end, file_len - 1)
                if start >= file_len or start > end:
                    f.close()
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{file_len}")
                    self.end_headers()
                    return None

                content_len = end - start + 1
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_len}")
                self.send_header("Content-Length", str(content_len))
                self.send_header("Last-Modified", self.date_time_string(fs.st_mtime))
                self.end_headers()
                f.seek(start)
                self._range_remaining = content_len
                return f

        self._range_remaining = None
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(file_len))
        self.send_header("Last-Modified", self.date_time_string(fs.st_mtime))
        self.end_headers()
        return f

    def copyfile(self, source, outputfile):
        remaining = getattr(self, "_range_remaining", None)
        bufsize = 64 * 1024
        try:
            if remaining is None:
                while True:
                    chunk = source.read(bufsize)
                    if not chunk:
                        break
                    outputfile.write(chunk)
            else:
                while remaining > 0:
                    chunk = source.read(min(bufsize, remaining))
                    if not chunk:
                        break
                    outputfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8789
    directory = sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(os.path.abspath(__file__))
    os.chdir(directory)
    mimetypes.add_type("audio/mpeg", ".mp3")
    mimetypes.add_type("video/mp4", ".mp4")
    server = ThreadingHTTPServer(("127.0.0.1", port), RangeRequestHandler)
    print(f"Range-enabled studio server listening on http://127.0.0.1:{port} ({directory})", flush=True)
    server.serve_forever()
