import json
import queue
import subprocess
import threading
import time
from typing import List, Optional

from .core import DreamError, icm, list_memories

TOOL = "icm_memory_update"
PROTOCOL = "2024-11-05"
START_TIMEOUT = 30
CALL_TIMEOUT = 180
STOP_TIMEOUT = 5
WORTH_A_SERVER = 4


class ServerError(DreamError):
    pass


def split_keywords(text: Optional[str]) -> List[str]:
    return [word.strip() for word in (text or "").split(",") if word.strip()]


class UpdateServer:
    def __init__(self, db: str, start_timeout: float = START_TIMEOUT, call_timeout: float = CALL_TIMEOUT):
        self.call_timeout = call_timeout
        self.number = 0
        self.lines: "queue.Queue[Optional[str]]" = queue.Queue()
        try:
            self.process = subprocess.Popen(
                ["icm", "--db", str(db), "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        except OSError as error:
            raise ServerError(f"icm serve did not start: {error}")
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            self._call("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                      "clientInfo": {"name": "icm-dream", "version": "1"}}, start_timeout)
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            tools = self._call("tools/list", {}, start_timeout).get("tools") or []
            if TOOL not in {tool.get("name") for tool in tools if isinstance(tool, dict)}:
                raise ServerError(f"icm serve has no {TOOL} tool")
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> "UpdateServer":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def _read(self) -> None:
        try:
            for line in self.process.stdout:
                self.lines.put(line)
        except (OSError, ValueError):
            pass
        self.lines.put(None)

    def _send(self, message: dict) -> None:
        try:
            self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError) as error:
            raise ServerError(f"icm serve stopped: {error}")

    def _call(self, method: str, params: dict, timeout: float) -> dict:
        self.number += 1
        number = self.number
        self._send({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self.lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                raise ServerError(f"icm serve did not answer {method} within {timeout:g} s")
            if line is None:
                raise ServerError("icm serve stopped")
            try:
                reply = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(reply, dict) or reply.get("id") != number:
                continue
            if reply.get("error"):
                raise ServerError(f"icm serve refused {method}: {reply['error']}")
            result = reply.get("result")
            if not isinstance(result, dict):
                raise ServerError(f"icm serve gave no result for {method}")
            return result

    def update(self, memory_id: str, content: str, importance: Optional[str] = None,
               keywords: Optional[List[str]] = None) -> None:
        arguments = {"id": memory_id, "content": content}
        if importance:
            arguments["importance"] = importance
        if keywords:
            arguments["keywords"] = list(keywords)
        result = self._call("tools/call", {"name": TOOL, "arguments": arguments}, self.call_timeout)
        text = " ".join(str(item.get("text", "")) for item in result.get("content") or [] if isinstance(item, dict))
        if result.get("isError") or memory_id not in text:
            raise ServerError(f"icm serve did not update {memory_id}: {text[:200]}")

    def close(self) -> None:
        process = self.process
        try:
            process.stdin.close()
        except (OSError, ValueError):
            pass
        for stop in (None, process.terminate, process.kill):
            if stop:
                stop()
            try:
                process.wait(STOP_TIMEOUT)
                break
            except subprocess.TimeoutExpired:
                continue
        self.reader.join(STOP_TIMEOUT)
        if not self.reader.is_alive():
            process.stdout.close()


class Updates:
    def __init__(self, db: str, pending: int, warm: bool = True):
        self.db = db
        self.by_server = 0
        self.by_cli = 0
        self.note = ""
        self.server: Optional[UpdateServer] = None
        if warm and pending >= WORTH_A_SERVER:
            try:
                self.server = UpdateServer(db)
            except ServerError as error:
                self.note = str(error)

    def __enter__(self) -> "Updates":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def close(self) -> None:
        if self.server is not None:
            server, self.server = self.server, None
            server.close()

    @property
    def writes(self) -> str:
        if self.by_server and self.by_cli:
            return "server, then cli"
        return "server" if self.by_server else "cli"

    def update(self, memory_id: str, content: str, importance: Optional[str] = None,
               keywords: Optional[str] = None) -> None:
        words = split_keywords(keywords)
        if self.server is not None:
            try:
                self.server.update(memory_id, content, importance, words)
                self.by_server += 1
                return
            except ServerError as error:
                self.note = str(error)
                self.close()
                if self.landed(memory_id, content, importance, words):
                    self.by_server += 1
                    return
        options = [f"--content={content}"]
        if importance:
            options.append(f"--importance={importance}")
        if words:
            options.append(f"--keywords={','.join(words)}")
        icm("update", *options, memory_id, db=self.db)
        self.by_cli += 1

    def landed(self, memory_id: str, content: str, importance: Optional[str], words: List[str]) -> bool:
        now = next((memory for memory in list_memories("--all", db=self.db) if memory["id"] == memory_id), None)
        return bool(
            now and now.get("summary") == content
            and (not importance or now.get("importance") == importance)
            and (not words or list(now.get("keywords") or []) == words)
        )
