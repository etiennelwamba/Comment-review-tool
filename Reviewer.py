"""Launch Comment Reviewer in a local web browser."""

from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from threading import Timer
from urllib.parse import parse_qs, urlsplit
import webbrowser

from comment_reviewer.ai import Provider, ProviderError, group_comments, topic_summary
from comment_reviewer.office import DECISION_LABELS, build_report, extract


WEB = Path(__file__).resolve().parent / "comment_reviewer" / "web"
MAX_BODY = 30 * 1024 * 1024
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
ENTRY_FIELDS = ("text", "file", "location", "kind", "author", "topic_hint", "context")


def valid_entries(entries, *, report=False):
    if not isinstance(entries, list) or not entries or len(entries) > 10000:
        raise ValueError("A review needs between 1 and 10,000 entries.")
    fields = ("id", "topic", "decision", "response") if report else ()
    for entry in entries:
        if (not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) for key in (*ENTRY_FIELDS, *fields))
                or not entry["text"].strip()):
            raise ValueError("A comment is missing information. Check the imported comments and try again.")
    if report:
        if len({entry["id"] for entry in entries}) != len(entries):
            raise ValueError("The decision log contains duplicate comment IDs.")
        if any(entry["decision"] not in DECISION_LABELS or not entry["topic"] or not entry["id"]
               or (entry["decision"] != "skip" and not entry["response"].strip()) for entry in entries):
            raise ValueError("Validate a decision on every comment before requesting a report.")
    return entries


class ReviewerHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Request paths can contain uploaded file names.
        pass

    def same_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def send_payload(self, status, data, content_type, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, data):
        self.send_payload(status, json.dumps(data).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        if not self.same_host():
            self.send_json(403, {"error": "Open the app using the local address shown in the terminal."})
            return
        asset = ASSETS.get(urlsplit(self.path).path)
        if asset is None:
            self.send_json(404, {"error": "Page not found."})
            return
        filename, content_type = asset
        self.send_payload(200, (WEB / filename).read_bytes(), content_type)

    def do_POST(self):
        if not self.same_host() or self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}":
            self.send_json(403, {"error": "Requests must come from the local Comment Reviewer page."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_BODY:
                self.send_json(413, {"error": "The upload or review request must be under 30 MB."})
                return
            self.connection.settimeout(30)
            data = self.rfile.read(size)
            self.connection.settimeout(None)
            route = urlsplit(self.path)
            if route.path == "/api/extract":
                if self.headers.get_content_type() != "application/octet-stream":
                    raise ValueError("Send a Word or Excel file.")
                name = parse_qs(route.query).get("name", [""])[0].replace("\\", "/").rsplit("/", 1)[-1]
                self.send_json(200, {"entries": extract(name, data)})
                return
            if self.headers.get_content_type() != "application/json":
                raise ValueError("The review request must use JSON.")
            try:
                request = json.loads(data)
            except (ValueError, UnicodeDecodeError) as error:
                raise ValueError("The review request could not be read.") from error
            if not isinstance(request, dict):
                raise ValueError("The review request could not be read.")
            self.handle_request(route.path, request)
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
        except ProviderError as error:
            self.send_json(502, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return

    def handle_request(self, path, request):
        settings = request.get("settings")
        if path == "/api/models":
            self.send_json(200, {"models": Provider(settings, need_model=False).models()})
        elif path == "/api/group":
            mode = request.get("mode")
            if mode not in ("auto", "all", "marked"):
                raise ValueError("Choose how to import text from the files.")
            comments = group_comments(Provider(settings), valid_entries(request.get("entries")), mode)
            self.send_json(200, {"comments": comments})
        elif path == "/api/report":
            provider = Provider(settings)
            groups = defaultdict(list)
            for entry in valid_entries(request.get("entries"), report=True):
                groups[entry["topic"]].append(entry)
            summaries = {topic: topic_summary(provider, topic, entries) for topic, entries in groups.items()}
            self.send_payload(200, build_report(groups, summaries),
                              "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                              "comment-review-report.docx")
        else:
            self.send_json(404, {"error": "Page not found."})


def main():
    with ThreadingHTTPServer(("127.0.0.1", 0), ReviewerHandler) as server:
        address = f"http://127.0.0.1:{server.server_port}"
        print(f"Comment Reviewer is running at {address}\nPress Ctrl+C to close it.", flush=True)
        if "--no-browser" not in sys.argv:
            opener = Timer(0.2, webbrowser.open, (address,))
            opener.daemon = True
            opener.start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
