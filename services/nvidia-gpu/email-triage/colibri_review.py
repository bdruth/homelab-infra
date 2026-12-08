"""Plan and review bounded, overlapping Qwen windows without storing message text."""
import json
import time
import urllib.error
import urllib.request

CHUNK_PROMPT_TOKENS = 2800
MAX_WINDOWS = 10
OVERLAP_CHARS = 400
WINDOW_TIMEOUT = 1200
REVIEW_TIMEOUT = 3120

SEGMENT_INSTRUCTIONS = (
    "\nReview only the current segment of one message. Use routine for a segment with no evidence "
    "of an actionable event and no qualification that could change another segment's interpretation. "
    "Use uncertain for conditional, disputed, superseded, or resolved events when this segment "
    "does not establish what actually happened. Evidence must come from this segment."
)

REPAIR_INSTRUCTIONS = (
    "\nCheck your classification again. For an actionable result, copy one contiguous quote "
    "of 8 to 200 characters exactly as it appears in the current field. Keep the words and "
    "punctuation. If you cannot find such a quote that supports the action, return uncertain."
)


def actionable_verdict(window):
    choices = (window.get("body") or {}).get("choices", [])
    if not choices or not isinstance(choices[0], dict) or choices[0].get("finish_reason") != "stop":
        return None
    message = choices[0].get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str) or message.get("tool_calls"):
        return None
    try:
        verdict = json.loads(message["content"])
    except ValueError:
        return None
    if not isinstance(verdict, dict) or verdict.keys() != {"category", "evidence"}:
        return None
    if verdict["category"] in ("personal_reply", "deadline", "payment_exception", "possible_compromise"):
        return verdict
    return None


def evidence_mismatch(verdict, segment):
    if verdict is None:
        return None
    evidence = verdict["evidence"]
    if not isinstance(evidence, str):
        return "not_text"
    length = len(evidence.encode("utf-16-le", errors="surrogatepass")) // 2
    if not 8 <= length <= 200:
        return "length"
    if evidence in segment:
        return "outer_whitespace" if evidence.strip() != evidence else None
    if " ".join(evidence.split()) in " ".join(segment.split()):
        return "whitespace"
    return "not_found"


def segment_messages(messages, message, start, end):
    segment = {**message, "current": message["current"][start:end], "review_scope": "segment"}
    return [
        {"role": "system", "content": messages[0]["content"] + SEGMENT_INSTRUCTIONS},
        {"role": "user", "content": json.dumps(segment, ensure_ascii=False, separators=(",", ":"))},
    ]


def plan_windows(messages, message, count, context, answer_tokens):
    text = message["current"]
    usable = context - answer_tokens
    full_count = count(messages)
    if full_count is not None and full_count <= usable:
        return [(0, len(text.encode()), messages)], True

    target = min(CHUNK_PROMPT_TOKENS, usable)
    offsets = [0]
    for char in text:
        offsets.append(offsets[-1] + len(char.encode()))
    windows = []
    start = 0
    covered = 0
    while covered < len(text) and len(windows) < MAX_WINDOWS:
        low = covered + 1
        high = min(len(text), start + 16000)
        end = covered
        while low <= high:
            middle = (low + high) // 2
            tokens = count(segment_messages(messages, message, start, middle))
            if tokens is not None and tokens <= target:
                end = middle
                low = middle + 1
            else:
                high = middle - 1
        if end <= covered:
            break
        if end < len(text):
            boundary = max(text.rfind("\n", max(covered, end - 400), end),
                           text.rfind(" ", max(covered, end - 200), end))
            if boundary > covered:
                end = boundary + 1
        prompt = segment_messages(messages, message, start, end)
        tokens = count(prompt)
        if tokens is None or tokens > target:
            break
        windows.append((offsets[start], offsets[end], prompt))
        covered = end
        start = max(start + 1, end - OVERLAP_CHARS)
    return windows, covered == len(text)


def classify_window(messages, answer_tokens, authorization, timeout):
    payload = {"model": "qwen38-iq3-pilot", "stream": False, "temperature": 0,
               "enable_thinking": False, "max_tokens": answer_tokens, "messages": messages}
    request = urllib.request.Request(
        "http://127.0.0.1:18081/v1/chat/completions", json.dumps(payload).encode(),
        headers={"Authorization": authorization, "Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            data = json.loads(response.read(65536))
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list):
            return {"status": 502}
        return {"status": 200, "body": {"choices": choices[:1]}}
    except urllib.error.HTTPError as error:
        error.close()
        return {"status": error.code}
    except (OSError, ValueError):
        return {"status": 503}


def classify_first_pass(messages, answer_tokens, _authorization, timeout, url, model):
    payload = {"model": model, "stream": False, "think": False, "keep_alive": "1m",
               "messages": messages, "options": {"num_ctx": 8192, "num_predict": answer_tokens, "temperature": 0}}
    request = urllib.request.Request(
        url + "/api/chat", json.dumps(payload).encode(), headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=min(120, timeout)) as response:
            data = json.loads(response.read(65536))
        used = data["prompt_eval_count"]
        if type(used) is not int or used <= 0 or used >= 8192 - answer_tokens:
            return {"status": 502}
        choice = {"finish_reason": data["done_reason"], "message": data["message"]}
        return {"status": 200, "body": {"choices": [choice]}}
    except urllib.error.HTTPError as error:
        error.close()
        return {"status": error.code}
    except (OSError, ValueError, TypeError, KeyError):
        return {"status": 503}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def review(messages, message, count, context, answer_tokens, authorization, classify=classify_window):
    started = time.monotonic()
    windows, complete = plan_windows(messages, message, count, context, answer_tokens)
    results = []
    for start, end, prompt in windows:
        remaining = REVIEW_TIMEOUT - (time.monotonic() - started)
        if remaining <= 0:
            break
        result = classify(prompt, answer_tokens, authorization, min(WINDOW_TIMEOUT, remaining))
        results.append({"start": start, "end": end, **result})
        if result["status"] != 200:
            break
    covered = complete and len(results) == len(windows) and all(result["status"] == 200 for result in results)
    report = {"windows": results, "complete": covered,
              "segmented": not (complete and len(windows) == 1 and windows[0][2] is messages)}
    if covered:
        body = message["current"].encode()
        for indexed, (window, (_, _, prompt)) in enumerate(zip(results, windows)):
            segment = body[window["start"]:window["end"]].decode()
            original = actionable_verdict(window)
            if evidence_mismatch(original, segment) not in ("length", "not_found", "not_text"):
                continue
            retry = [{**prompt[0], "content": prompt[0]["content"] + REPAIR_INSTRUCTIONS}, prompt[1]]
            tokens = count(retry)
            remaining = REVIEW_TIMEOUT - (time.monotonic() - started)
            if tokens is None or tokens + answer_tokens > context or remaining <= 0:
                break
            result = classify(retry, answer_tokens, authorization, min(WINDOW_TIMEOUT, remaining))
            verified = actionable_verdict(result) if result["status"] == 200 else None
            if (verified is not None and verified["category"] == original["category"]
                    and evidence_mismatch(verified, segment) is None):
                results[indexed] = {"start": window["start"], "end": window["end"], **result}
                report["citation_retry"] = "recovered"
            else:
                report["citation_retry"] = "unresolved"
            break
    return report
