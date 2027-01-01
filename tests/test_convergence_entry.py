import io
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from mangroo import mcp_server as mcp
from scripts import launch_mangroo as launch, run_mcp


class EntryTests(unittest.TestCase):
    def call(self, name, args, data=b"", status=200):
        response = io.BytesIO(data)
        response.status = status
        with patch.object(mcp, "HTTPConnection") as connection:
            self.connection = connection
            connection.return_value.getresponse.return_value = response
            return mcp.dispatch(None, {
                "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args},
            }, v2=True)["result"]

    def test_legacy_and_opt_in_stdio(self):
        self.assertEqual(mcp.tool_names(), [
            "briefing", "analyze_article", "storm_list", "storm_get", "storm_generate", "wiki_term",
        ])
        for enabled in (False, True):
            out = io.StringIO()
            mcp.serve(None, io.StringIO('{"method":"tools/list","id":1}\n'), out, v2=enabled)
            names = [t["name"] for t in json.loads(out.getvalue())["result"]["tools"]]
            self.assertEqual(names, mcp.tool_names() + (["v2_analyze", "v2_interrogate", "v2_storm"] if enabled else []))

    def test_analysis_modes_and_storm(self):
        key = "a" * 64
        data = json.dumps({"id": key}).encode()
        for name, mode in (("v2_analyze", "article"), ("v2_interrogate", "claim")):
            result = self.call(name, {"input": "안녕"}, b"event: stage\ndata: {}\n\nevent: done\ndata: " + data + b"\r\n\r\n")
            self.assertEqual(json.loads(result["content"][0]["text"]), {"id": key})
            self.connection.assert_called_once_with("127.0.0.1", 8766, timeout=180)
            args = self.connection.return_value.request.call_args.args
            self.assertEqual(args[:2], ("POST", "/api/v2/analyze/stream"))
            self.assertEqual(json.loads(args[2]), {"mode": mode, "input": "안녕"})
        body = {"topic": "주제", "id": key}
        result = self.call("v2_storm", body, b'{"mode":"extractive"}')
        self.assertFalse(result["isError"])
        args = self.connection.return_value.request.call_args.args
        self.assertEqual(args[:2], ("POST", "/api/v2/storm"))
        self.assertEqual(json.loads(args[2]), body)

    def test_stream_failures_and_redirects(self):
        for status, data in (
            (200, b"event: error\ndata: {}\n\n"), (200, b"event: analysis\ndata: {}\n\n"),
            (200, b"event: done\ndata: broken\n\n"), (307, b"event: done\ndata: {}\n\n"),
        ):
            result = self.call("v2_analyze", {"input": "test"}, data, status)
            self.assertTrue(result["isError"])
            self.connection.return_value.request.assert_called_once()
            self.connection.return_value.close.assert_called_once()

    def test_invalid_inputs_never_connect(self):
        for name, args in (
            ("v2_analyze", {"input": "test", "base_url": "https://example.invalid"}),
            ("v2_interrogate", {"input": " "}),
            ("v2_storm", {"topic": "test", "id": "invalid"}),
        ):
            self.assertTrue(self.call(name, args)["isError"])
            self.connection.assert_not_called()

    def test_legacy_opens_only_on_first_legacy_call(self):
        config = SimpleNamespace(load_live_keys=Mock())
        factory = Mock()
        factory.return_value.list_storm.return_value = {}
        modules = {"mangroo.config": config, "mangroo.api.server": SimpleNamespace(MangrooService=factory)}
        messages = [
            {"id": 1, "method": "tools/list"},
            {"id": 2, "method": "tools/call", "params": {"name": "v2_analyze", "arguments": {"input": "test"}}},
        ]
        with patch.dict(sys.modules, modules), patch.object(sys, "argv", ["run_mcp.py", "--v2", "--port", "18766"]), \
                patch.object(mcp, "HTTPConnection") as connection, patch.object(sys, "stdout", io.StringIO()):
            reply = io.BytesIO(b"event: done\ndata: {}\n\n")
            reply.status = 200
            connection.return_value.getresponse.return_value = reply
            with patch.object(sys, "stdin", io.StringIO("\n".join(map(json.dumps, messages)))):
                self.assertEqual(run_mcp.main(), 0)
            connection.assert_called_once_with("127.0.0.1", 18766, timeout=180)
            config.load_live_keys.assert_not_called()
            factory.assert_not_called()
            legacy = json.dumps({"id": 3, "method": "tools/call", "params": {"name": "storm_list"}})
            with patch.object(sys, "stdin", io.StringIO(legacy + "\n" + legacy)):
                self.assertEqual(run_mcp.main(), 0)
            factory.assert_called_once_with()
            factory.return_value.close.assert_called_once_with()

    def test_port_and_smoke_survive_reexec(self):
        with patch.object(sys, "argv", ["launcher", "--smoke", "--port", "18766"]), \
                patch.object(sys, "prefix", "different"), patch.object(os, "access", return_value=True), \
                patch.object(os, "execv", side_effect=SystemExit) as execute, self.assertRaises(SystemExit):
            launch.main()
        self.assertEqual(execute.call_args.args[1][2:], ["--smoke", "--port", "18766"])

    def test_build_once_without_install(self):
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            web = tmp / "v2/web"
            (web / "node_modules").mkdir(parents=True)
            uvicorn = Mock()
            app = object()
            config = SimpleNamespace(load_live_keys=Mock())
            modules = {"mangroo.config": config, "uvicorn": uvicorn, "v2.backend.server": SimpleNamespace(app=app)}
            with patch.object(launch, "ROOT", tmp), patch.object(launch, "VENV", Path(sys.prefix)), \
                    patch.dict(sys.modules, modules), patch.object(sys, "path", sys.path.copy()), \
                    patch.object(sys, "argv", ["launcher"]), patch.object(os, "chdir"), \
                    patch.object(launch.subprocess, "run") as build:
                self.assertEqual(launch.main(), 0)
                (web / "dist").mkdir()
                self.assertEqual(launch.main(), 0)
                build.assert_called_once_with(["npm", "run", "build"], cwd=web, check=True)
                uvicorn.run.assert_called_with(app, host="127.0.0.1", port=8766, lifespan="on")
                self.assertEqual(config.load_live_keys.call_count, 2)

    @unittest.skipUnless(all(importlib.util.find_spec(k) for k in ("fastapi", "trafilatura", "requests", "lxml", "numpy")),
                         "v2 dependencies required")
    def test_smoke_from_other_directory_and_repeat_v2_migration(self):
        with patch.object(os, "getenv", return_value=None):
            from v2.backend import library, synthesize
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            uvicorn = Mock()
            app = object()
            config = SimpleNamespace(load_live_keys=Mock())
            modules = {"mangroo.config": config, "uvicorn": uvicorn, "v2.backend.server": SimpleNamespace(app=app)}
            old = Path.cwd()
            try:
                with patch.object(launch, "ROOT", tmp), patch.object(launch, "VENV", Path(sys.prefix)), \
                        patch.object(sys, "argv", ["launcher", "--port", "18766", "--smoke"]), \
                        patch.object(synthesize, "RUNTIME", tmp / "v2/runtime"), \
                        patch.object(launch.subprocess, "run") as build, patch.object(sys, "addaudithook"), \
                        patch.dict(sys.modules, modules), patch.object(sys, "path", sys.path.copy()):
                    for _ in range(2):
                        os.chdir(tmp.parent)
                        self.assertEqual(launch.main(), 0)
                        self.assertEqual(Path.cwd(), tmp.resolve())
                    uvicorn.run.assert_called_with(app, host="127.0.0.1", port=18766, lifespan="off")
                    config.load_live_keys.assert_not_called()
                    build.assert_not_called()
                    self.assertFalse((tmp / "runtime").exists())
                    self.assertTrue((tmp / "v2/runtime/v2.sqlite3").is_file())
                    with library.db() as db:
                        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    self.assertTrue({"v2_1", "reports", "folders", "bookmarks", "dispatches"} <= names)
            finally:
                os.chdir(old)


if __name__ == "__main__":
    unittest.main()
