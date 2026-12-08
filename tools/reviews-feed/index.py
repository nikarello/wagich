"""Refresh the reviews snapshot from WAGICH's public Telegram channel."""

import argparse
import json
import os
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from time import sleep
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

CHANNELS = tuple(
    f"https://{host}/s/wagichreview"
    for host in ("t.me", "telegram.me", "telegram.dog")
)
LIMIT = 6
MAX_HTML_BYTES = 2_000_000
TIMEOUT = 8
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input",
             "link", "meta", "param", "source", "track", "wbr"}


class ReviewParser(HTMLParser):
    """Extract plain text, timestamp and photo URLs from each public post."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.posts = {}
        self.post = None
        self.depth = 0
        self.text_depth = None
        self.author_depth = None

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        classes = (attrs.get("class") or "").split()
        post = re.fullmatch(r"wagichreview/(\d+)", attrs.get("data-post") or "")
        if self.post is None:
            if not post or "tgme_widget_message" not in classes:
                return
            self.post = {"id": int(post[1]), "date": "", "author": "", "text": "", "photos": []}
            self.depth = 0

        if tag not in VOID_TAGS:
            self.depth += 1
        if "tgme_widget_message_text" in classes:
            self.text_depth = self.depth
        if "tgme_widget_message_forwarded_from_name" in classes:
            self.author_depth = self.depth
        if self.text_depth is not None and tag == "br":
            self.handle_data("\n")
        if self.text_depth is not None and tag == "img" and attrs.get("alt"):
            self.handle_data(attrs["alt"])
        if tag == "time" and "time" in classes and attrs.get("datetime"):
            self.post["date"] = attrs["datetime"]
        if "tgme_widget_message_photo_wrap" in classes:
            match = re.search(
                r"""background-image:\s*url\(['"]([^'"]+)['"]\)""",
                attrs.get("style") or "",
            )
            if match:
                src = urlsplit(match[1])
                if (src.scheme == "https"
                        and re.fullmatch(r"cdn\d+\.telesco\.pe", src.netloc)
                        and src.path.startswith("/file/")
                        and match[1] not in self.post["photos"]):
                    self.post["photos"].append(match[1])

    def handle_data(self, data):
        if self.post is None:
            return
        if self.text_depth is not None:
            self.post["text"] += data
        if self.author_depth is not None:
            self.post["author"] += data

    def handle_endtag(self, tag):
        if self.post is None or tag in VOID_TAGS:
            return
        if self.depth == self.text_depth:
            self.text_depth = None
        if self.depth == self.author_depth:
            self.author_depth = None
        self.depth -= 1
        if self.depth == 0:
            self.post["text"] = self.post["text"].strip()
            self.post["author"] = self.post["author"].strip()
            self.posts[self.post["id"]] = self.post
            self.post = None


def build_snapshot(html):
    parser = ReviewParser()
    parser.feed(html)
    parser.close()
    posts = sorted(parser.posts.values(), key=lambda post: post["id"], reverse=True)[:LIMIT]
    if len(posts) != LIMIT:
        raise ValueError(f"Expected {LIMIT} Telegram posts, found {len(posts)}")
    if not any(post["text"] or post["photos"] for post in posts):
        raise ValueError("No review text or photos found in the Telegram response")
    for post in posts:
        if datetime.fromisoformat(post["date"]).tzinfo is None:
            raise ValueError("Telegram timestamp has no timezone")
    return {
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "posts": posts,
    }


def fetch_snapshot():
    failures = []
    for channel in CHANNELS:
        try:
            request = Request(channel, headers={"User-Agent": "WAGICH reviews feed"})
            with urlopen(request, timeout=TIMEOUT) as response:
                html = response.read(MAX_HTML_BYTES + 1)
            if len(html) > MAX_HTML_BYTES:
                raise ValueError("Telegram response exceeds size limit")
            return build_snapshot(html.decode("utf-8"))
        except (OSError, ValueError) as error:
            failures.append(f"{urlsplit(channel).hostname}: {error}")
    raise RuntimeError("Could not read the public Telegram feed. " + "; ".join(failures))


def encode(snapshot):
    return json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def upload_snapshot(bucket, token, body):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
        raise ValueError("Set REVIEWS_BUCKET to the name of the dedicated reviews bucket")
    request = Request(
        f"https://storage.yandexcloud.net/{bucket}/feed.json",
        data=body,
        method="PUT",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "public, max-age=300",
        },
    )
    with urlopen(request, timeout=TIMEOUT):
        pass


def handler(event, context):
    """Yandex Cloud Functions entry point (index.handler)."""
    bucket = os.environ["REVIEWS_BUCKET"]
    token = context.token["access_token"]
    snapshot = fetch_snapshot()
    upload_snapshot(bucket, token, encode(snapshot))
    return {"updatedAt": snapshot["updatedAt"], "count": len(snapshot["posts"])}


def serve_preview(port):
    """Serve the same JSON locally and refresh it on the production cadence."""
    snapshot = encode(fetch_snapshot())

    def refresh():
        nonlocal snapshot
        while True:
            sleep(86_400)
            try:
                snapshot = encode(fetch_snapshot())
            except RuntimeError as error:
                print(f"Preview refresh failed: {error}", flush=True)

    class PreviewHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/feed.json":
                self.send_error(404)
                return
            body = snapshot
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", port), PreviewHandler)
    Thread(target=refresh, daemon=True).start()
    print(f"Reviews preview: http://127.0.0.1:{port}/feed.json", flush=True)
    with server:
        server.serve_forever()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--serve", type=int, metavar="PORT")
    options = cli.parse_args()
    if options.serve:
        serve_preview(options.serve)
    else:
        print(json.dumps(fetch_snapshot(), ensure_ascii=True))
