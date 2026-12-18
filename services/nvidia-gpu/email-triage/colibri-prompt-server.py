"""Count exact Qwen prompts and review full messages or sequential windows."""
import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
from ipaddress import ip_address
import json
import os
from pathlib import Path
import subprocess
import sys
import syslog
from threading import Lock
from urllib.parse import urlsplit

from colibri_review import actionable_verdict, classify_first_pass, classify_window, evidence_mismatch, review


class Counter(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def report_failure(self, stage, status):
        syslog.syslog(syslog.LOG_WARNING, f"colibri-email-triage endpoint={self.path} stage={stage} status={status}")

    def count(self, messages):
        prompt = self.server.render(messages, enable_thinking=False).encode()
        if len(prompt) >= 262144:
            return None
        result = subprocess.run(self.server.command, input=prompt, check=True, timeout=12, capture_output=True)
        count = int(result.stdout)
        if count < 1:
            raise ValueError()
        return count

    def do_POST(self):
        self.connection.settimeout(10)
        if not hmac.compare_digest(self.headers.get("Authorization", ""), self.server.auth):
            self.reply(401, {"error": "authentication_required"})
            return
        if self.path not in ("/count", "/review", "/first-pass"):
            self.reply(404, {"error": "unknown_endpoint"})
            return
        if self.server.first_pass_only and self.path != "/first-pass":
            self.reply(404, {"error": "unknown_endpoint"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1200000:
                self.reply(413, {"error": "prompt_bytes_exceeded"})
                return
            body = json.loads(self.rfile.read(length))
            messages = body["messages"]
            if not isinstance(messages, list) or len(messages) != 2 or any(
                not isinstance(message, dict) or set(message) != {"role", "content"}
                or message["role"] != role or not isinstance(message["content"], str)
                for role, message in zip(("system", "user"), messages)
            ):
                raise ValueError()
            if self.path != "/count":
                message = json.loads(messages[1]["content"])
                if not isinstance(message, dict) or not isinstance(message.get("current"), str) or not message["current"]:
                    raise ValueError()
        except (ValueError, KeyError, TypeError, OSError):
            self.reply(400, {"error": "invalid_prompt"})
            return

        try:
            if self.path == "/count":
                count = self.count(messages)
                if count is None:
                    self.reply(413, {"error": "prompt_bytes_exceeded"})
                    return
                self.reply(200, {"prompt_tokens": count, "context_tokens": self.server.context})
            elif self.path == "/first-pass" and self.server.first_pass is None:
                self.reply(503, {"error": "first_pass_disabled"})
            elif self.path == "/first-pass" and length > 6500:
                self.reply(413, {"error": "first_pass_prompt_too_large"})
            elif self.server.review_lock.acquire(blocking=False):
                try:
                    if self.path == "/first-pass":
                        window = self.server.first_pass(messages, 160, self.server.auth, 120)
                        result = {"windows": [{"start": 0, "end": len(message["current"].encode()), **window}],
                                  "complete": window["status"] == 200, "segmented": False}
                    else:
                        result = review(messages, message, self.count, self.server.context, 160,
                                        self.server.auth, self.server.classify)
                finally:
                    self.server.review_lock.release()
                current = message["current"].encode() if self.path == "/review" else None
                if result.get("citation_retry") == "recovered":
                    syslog.syslog(syslog.LOG_INFO, "colibri-email-triage endpoint=/review stage=evidence_retry_recovered status=200")
                for window in result["windows"]:
                    if window["status"] != 200:
                        self.report_failure("inference", window["status"])
                        break
                    if current is not None:
                        segment = current[window["start"]:window["end"]].decode()
                        mismatch = evidence_mismatch(actionable_verdict(window), segment)
                        if mismatch is not None:
                            self.report_failure(f"evidence_{mismatch}", 200)
                self.reply(200, result)
            else:
                self.report_failure("busy", 503)
                self.reply(503, {"error": "review_busy"})
        except (subprocess.SubprocessError, OSError, ValueError) as error:
            stage = "tokenizer"
            if isinstance(error, subprocess.TimeoutExpired):
                stage = "tokenizer_timeout"
            elif isinstance(error, subprocess.CalledProcessError):
                stage = "tokenizer_process"
            self.report_failure(stage, 503)
            self.reply(503, {"error": "tokenizer_unavailable"})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("colibri_source", type=Path)
    parser.add_argument("count_binary", type=Path)
    parser.add_argument("tokenizer", type=Path)
    parser.add_argument("context", type=int)
    parser.add_argument("--first-pass-only", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.colibri_source))
    from openai_server import render_chat_qwen38

    ollama_url = os.environ.get("COLIBRI_OLLAMA_URL", "").rstrip("/")
    ollama_model = os.environ.get("COLIBRI_OLLAMA_MODEL", "")
    first_pass = None
    if ollama_url or ollama_model:
        address = urlsplit(ollama_url)
        if (not ollama_model or address.scheme != "http" or not address.hostname or address.username
                or address.password or address.path or address.query or address.fragment
                or not ip_address(address.hostname).is_private):
            raise ValueError("The optional first pass requires a private Ollama HTTP origin and model name")
        first_pass = partial(classify_first_pass, url=ollama_url, model=ollama_model)
    if args.first_pass_only and first_pass is None:
        parser.error("The standalone first pass requires an Ollama origin and model.")

    with ThreadingHTTPServer(("127.0.0.1", 18083 if args.first_pass_only else 18082), Counter) as server:
        server.auth = "Bearer " + os.environ["COLI_API_KEY"]
        server.command = [args.count_binary, args.tokenizer]
        server.context = args.context
        server.render = render_chat_qwen38
        server.classify = classify_window
        server.first_pass = first_pass
        server.first_pass_only = args.first_pass_only
        server.review_lock = Lock()
        server.serve_forever()


if __name__ == "__main__":
    main()
