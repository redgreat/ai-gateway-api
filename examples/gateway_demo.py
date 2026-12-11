"""本机 AI 网关 Demo。运行 python examples/gateway_demo.py。"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import yaml

HERE = Path(__file__).resolve().parent


class Gateway(BaseHTTPRequestHandler):
    def do_GET(self):
        # 只提供测试页。YAML 由 Python 在本地读取。
        if self.path != "/":
            return self.send_error(404)
        self.reply(200, (HERE / "gateway_demo.html").read_bytes(), "text/html; charset=utf-8")

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        if self.headers.get("Authorization") != f"Bearer {config['gateway_key']}":
            return self.send_error(401, "Invalid gateway key")
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        except ValueError:
            return self.send_error(400, "Invalid JSON")
        if not isinstance(body, dict) or body.get("model") != "report-draft" or body.get("stream"):
            return self.send_error(400, "Use report-draft with stream=false")

        # 页面可为本次请求指定供应商，普通 API 调用使用 YAML 中的默认值。
        provider = self.headers.get("X-Demo-Provider", config["default_provider"])
        route = config["providers"].get(provider)
        if not route or not route["base_url"] or not route["api_key"]:
            return self.send_error(400, "Configure this provider in gateway_demo.yml")

        # 转发前，把业务别名换成供应商的真实模型，并换用供应商 Key。
        body["model"] = route["model"]
        print(f"report-draft -> {provider}/{body['model']}", flush=True)
        request = Request(route["base_url"].rstrip("/") + "/chat/completions", json.dumps(body).encode(), {
            "Authorization": f"Bearer {route['api_key']}",
            "Content-Type": "application/json",
        })
        try:
            with urlopen(request, timeout=60) as response:
                self.reply(response.status, response.read())
        except HTTPError as error:
            with error:
                self.reply(error.code, error.read())
        except (URLError, TimeoutError):
            self.send_error(502, "Upstream unavailable")

    def reply(self, status, data, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    config = yaml.safe_load((HERE / "gateway_demo.yml").read_text(encoding="utf-8-sig"))
    if not config.get("gateway_key"):
        raise SystemExit("Set gateway_key in gateway_demo.yml.")
    print("http://127.0.0.1:8000", flush=True)
    HTTPServer(("127.0.0.1", 8000), Gateway).serve_forever()
