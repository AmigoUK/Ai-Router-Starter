"""Synthetic session logs for the tests."""

import datetime
import json


def iso(at):
    moment = datetime.datetime.fromtimestamp(at, datetime.timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def utc(*parts):
    return datetime.datetime(*parts, tzinfo=datetime.timezone.utc).timestamp()


def claude(at, kind="assistant", session="s1", folder="/w/website", content=None, **fields):
    content = [{"type": "text", "text": "zażółć"}] if content is None else content
    return json.dumps({"type": kind, "timestamp": iso(at), "sessionId": session, "cwd": folder,
                       "message": {"content": content}, **fields}, ensure_ascii=False)


def codex_start(at, session="c1", folder="/w/website"):
    return json.dumps({"type": "session_meta", "timestamp": iso(at),
                       "payload": {"id": session, "cwd": folder, "timestamp": iso(at)}})


def codex(at, kind="token_count", **payload):
    return json.dumps({"type": "event_msg", "timestamp": iso(at), "payload": {"type": kind, **payload}})


def write(path, lines, mode="a"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, mode, encoding="utf-8") as file:
        file.write("".join(line + "\n" for line in lines))
