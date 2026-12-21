#!/usr/bin/env python3
"""Prove which filename_prefix tokens a running backend actually expands.

usage: check_filename_tokens.py [port] [--linked] [--host HOST]

Submits a one-node SaveText prompt (instant, no models) whose prefix mixes the
backend tokens with a %date:...% token, then reads the produced filename back
from /history. Use it before promising a user a filename format:

  * %year% %month% %day% %hour% %minute% %second%  -> expanded by folder_paths
    for every save node, including SaveText and linked prefixes.
  * %date:yyyy-MM-dd% and %Node.widget%            -> expanded only by the
    frontend whitelist (saveImageExtraOutput.ts); in SaveText or from /api/prompt
    they survive verbatim in the filename.

--linked sends the same prefix through a PrimitiveStringMultiline link instead of
writing it into the widget, which is the shape that lets a runtime STRING (a
partner task id, a prompt tag) share a filename with the date.
"""
import argparse
import json
import sys
import time
import urllib.request

PROBE = "probe_%year%%month%%day%_%hour%%minute%%second%_date:%date:yyyy-MM-dd%"


def post(host, port, body):
    url = "http://%s:%d/prompt" % (host, port)
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))


def history(host, port, pid):
    url = "http://%s:%d/history/%s" % (host, port, pid)
    return json.load(urllib.request.urlopen(url, timeout=10))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("port", nargs="?", default="8188")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--linked", action="store_true",
                    help="deliver the prefix through a string-node link")
    a = ap.parse_args()

    if a.linked:
        prompt = {
            "1": {"class_type": "PrimitiveStringMultiline", "inputs": {"value": PROBE + "_RUNTIMEID"}},
            "2": {"class_type": "SaveText", "inputs": {
                "text": "token probe", "filename_prefix": ["1", 0], "format": "txt"}},
        }
        out_node = "2"
    else:
        prompt = {"1": {"class_type": "SaveText", "inputs": {
            "text": "token probe", "filename_prefix": PROBE, "format": "txt"}}}
        out_node = "1"

    r = post(a.host, a.port, {"prompt": prompt, "client_id": "filename-token-probe"})
    pid = r["prompt_id"]
    for _ in range(60):
        h = history(a.host, a.port, pid)
        if h.get(pid):
            entry = h[pid]
            if entry.get("status", {}).get("status_str") != "success":
                print("FAILED:", json.dumps(entry.get("status", {}))[:400])
                return 1
            files = entry.get("outputs", {}).get(out_node, {}).get("files", [])
            if not files:
                print("no file reported:", json.dumps(entry.get("outputs", {}))[:400])
                return 1
            name = files[0]["filename"]
            print("filename:", name)
            print("backend tokens expanded:", "%year%" not in name)
            # the frontend-only token must be gone only when a frontend pass ran
            print("%date: token survived:", "%date:" in name)
            print("runtime id present:", "RUNTIMEID" in name if a.linked else "n/a")
            print("(trailing _00001 counter is always appended)")
            return 0
        time.sleep(0.5)
    print("timed out waiting for the probe to finish")
    return 1


if __name__ == "__main__":
    sys.exit(main())
