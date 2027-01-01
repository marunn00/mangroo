"""Stdlib JSON-RPC MCP server with optional local v2 tools."""

from __future__ import annotations

import json
import re
import sys
from http.client import HTTPConnection, HTTPException
from typing import Any

PROTOCOL = "2024-11-05"
_TOOLS = (
    {
        "name": "briefing",
        "description": "Public briefing. live_only drops fixtures and wiki.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer"},
                "live_only": {"type": "boolean"},
                "lens": {"type": "string"},
            },
        },
    },
    {
        "name": "analyze_article",
        "description": "Chronology, related reading, and claim checks. User text is not evidence.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "url": {"type": "string"},
                "event_id": {"type": "string"},
                "live": {"type": "boolean"},
            },
        },
    },
    {
        "name": "storm_list",
        "description": "Cached STORM dossiers and the daily model budget.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "storm_get",
        "description": "One cached dossier by slug.",
        "inputSchema": {
            "type": "object",
            "properties": {"slug": {"type": "string"}},
            "required": ["slug"],
        },
    },
    {
        "name": "storm_generate",
        "description": "Build a Korean dossier from live ledger quotes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string"},
                "event_id": {"type": "string"},
                "refresh": {"type": "boolean"},
            },
            "required": ["topic"],
        },
    },
    {
        "name": "wiki_term",
        "description": "One public wiki card.",
        "inputSchema": {
            "type": "object",
            "properties": {"term": {"type": "string"}},
            "required": ["term"],
        },
    },
)


_V2_MODES = {"v2_analyze": "article", "v2_interrogate": "claim"}
_V2_TOOLS = (
    *(
        {
            "name": name,
            "description": description,
            "inputSchema": {
                "type": "object", "additionalProperties": False,
                "properties": {"input": {"type": "string", "minLength": 1, "maxLength": 30000}},
                "required": ["input"],
            },
        }
        for name, description in (
            ("v2_analyze", "기사 주소 또는 본문을 분석합니다. 외부 조회·모델 비용이 발생할 수 있습니다."),
            ("v2_interrogate", "가설의 논리와 반대 근거를 심문합니다. 외부 조회·모델 비용이 발생할 수 있습니다."),
        )
    ),
    {
        "name": "v2_storm",
        "description": "저장된 분석 id로 STORM 보고서를 만듭니다. 모델 비용이 발생할 수 있습니다.",
        "inputSchema": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "topic": {"type": "string", "minLength": 1, "maxLength": 180},
                "id": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            },
            "required": ["topic", "id"],
        },
    },
)


def _v2_response(response: Any, stream: bool) -> dict[str, Any]:
    if response.status != 200:
        raise ValueError(f"v2 HTTP {response.status}")
    if not stream:
        result = json.loads(response.read())
        if not isinstance(result, dict):
            raise ValueError("STORM 응답 형식 오류")
        return result
    event = ""
    data = []
    for raw in response:
        line = raw.decode("utf-8").rstrip("\r\n")
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line:
            if event == "error":
                raise ValueError("v2 분석 오류: 입력과 원문 접근 여부를 확인하세요.")
            if event == "done":
                result = json.loads("\n".join(data))
                if not isinstance(result, dict):
                    raise ValueError("v2 분석 응답 형식 오류")
                return result
            event, data = "", []
    raise ValueError("v2 분석이 완료되기 전에 연결이 종료되었습니다.")


def _v2_tool(name: str, arguments: dict[str, Any], port: int) -> dict[str, Any]:
    stream = name in _V2_MODES
    field, limit = ("input", 30000) if stream else ("topic", 180)
    value = arguments.get(field)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{field}: 1~{limit}자 문자열이 필요합니다.")
    if stream:
        if set(arguments) != {"input"}:
            raise ValueError("input만 지정하세요.")
        path = "/api/v2/analyze/stream"
        body = {"input": value.strip(), "mode": _V2_MODES[name]}
    else:
        key = arguments.get("id")
        if set(arguments) != {"topic", "id"} or not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("topic과 저장된 분석 id를 지정하세요.")
        path = "/api/v2/storm"
        body = {"topic": value.strip(), "id": key}
    conn = HTTPConnection("127.0.0.1", port, timeout=180)
    try:
        conn.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
        with conn.getresponse() as response:
            return _v2_response(response, stream)
    finally:
        conn.close()


def tool_names(*, v2: bool = False) -> list[str]:
    return [tool["name"] for tool in (_TOOLS + _V2_TOOLS if v2 else _TOOLS)]


def dispatch(service: Any, message: dict[str, Any], *, v2: bool = False, port: int = 8766) -> dict[str, Any] | None:
    method = str(message.get("method") or "")
    if "id" not in message and method.startswith("notifications/"):
        return None
    request_id = message.get("id")
    try:
        result = _call(service, method, message.get("params") if isinstance(message.get("params"), dict) else {}, v2, port)
    except Exception as exc:
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32000, "message": type(exc).__name__},
        }
    if result is None and method.startswith("notifications/"):
        return None
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _call(service: Any, method: str, params: dict[str, Any], v2: bool, port: int) -> Any:
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "mangroo", "version": "0.1"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [dict(tool) for tool in (_TOOLS + _V2_TOOLS if v2 else _TOOLS)]}
    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if name not in tool_names(v2=v2):
            raise KeyError(name)
        if name in _V2_MODES or name == "v2_storm":
            try:
                payload = _v2_tool(name, arguments, port)
            except (OSError, HTTPException, UnicodeError, json.JSONDecodeError):
                return {"content": [{"type": "text", "text": f"로컬 v2 서버({port}) 연결과 응답을 확인하세요."}], "isError": True}
            except ValueError as exc:
                return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
        else:
            payload = _tool(service, name, arguments)
        return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}], "isError": False}
    if method.startswith("notifications/"):
        return None
    raise KeyError(method)


def _tool(service: Any, name: str, arguments: dict[str, Any]) -> Any:
    if name == "briefing":
        limit = arguments.get("limit", 10)
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError("limit")
        return service.briefing(
            lens_id=str(arguments.get("lens") or "semi_sales"),
            limit=limit,
            live_only=bool(arguments.get("live_only")),
            live_llm=False,
        )
    if name == "analyze_article":
        return service.analyze(
            {
                "text": arguments.get("text"),
                "url": arguments.get("url"),
                "event_id": arguments.get("event_id"),
                "live": bool(arguments.get("live")),
            }
        )
    if name == "storm_list":
        return service.list_storm()
    if name == "storm_get":
        row = service.get_storm(str(arguments.get("slug") or ""))
        if row is None:
            raise KeyError("slug")
        return row
    if name == "storm_generate":
        return service.post_storm(
            {
                "topic": arguments.get("topic"),
                "event_id": arguments.get("event_id"),
                "refresh": bool(arguments.get("refresh")),
            }
        )
    if name == "wiki_term":
        return service.wiki_term(str(arguments.get("term") or ""))
    raise KeyError(name)


def serve(service: Any, stdin: Any = None, stdout: Any = None, *, v2: bool = False, port: int = 8766) -> None:
    incoming = stdin if stdin is not None else sys.stdin
    outgoing = stdout if stdout is not None else sys.stdout
    while True:
        message = _read_message(incoming)
        if message is None:
            return
        response = dispatch(service, message, v2=v2, port=port)
        if response is not None:
            _write_message(outgoing, response)


def _read_message(incoming: Any) -> dict[str, Any] | None:
    line = incoming.readline()
    if not line:
        return None
    if isinstance(line, bytes):
        text = line.decode("utf-8")
    else:
        text = line
    if text.lower().startswith("content-length:"):
        length = int(text.split(":", 1)[1].strip())
        while True:
            extra = incoming.readline()
            if not extra:
                return None
            extra_text = extra.decode("utf-8") if isinstance(extra, bytes) else extra
            if extra_text in ("\r\n", "\n"):
                break
        body = incoming.read(length)
        if isinstance(body, bytes):
            body = body.decode("utf-8")
        return json.loads(body)
    stripped = text.strip()
    if not stripped:
        return _read_message(incoming)
    return json.loads(stripped)


def _write_message(outgoing: Any, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if "b" in getattr(outgoing, "mode", ""):
        outgoing.write((raw + "\n").encode("utf-8"))
    else:
        outgoing.write(raw + "\n")
    outgoing.flush()
