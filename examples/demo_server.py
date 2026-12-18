"""A tiny fake WordPress site for the offline demo.

It deliberately has the classic surface issues (generator meta with a
version, missing security headers, public users endpoint, xmlrpc enabled,
readable readme.html) so the agent has something real to find — without
touching anyone else's site.

    python examples/demo_server.py          # http://127.0.0.1:8765
    python -m wp_surface_agent.agent http://127.0.0.1:8765
"""

from http.server import BaseHTTPRequestHandler, HTTPServer

HOMEPAGE = """<!doctype html><html><head>
<meta name="generator" content="WordPress 6.4.2">
<title>Demo Blog</title></head><body>
<h1>Demo Blog</h1>
""" + "<p>lorem ipsum dolor sit amet, consectetur adipiscing elit.</p>\n" * 120 + """
</body></html>"""

ROUTES = {
    "/": (200, "text/html", HOMEPAGE, {"X-Powered-By": "PHP/8.1.0"}),
    "/wp-json/": (200, "application/json",
                  '{"name":"Demo Blog","namespaces":["wp/v2"]}', {}),
    "/wp-json/wp/v2/users": (200, "application/json",
                             '[{"id":1,"name":"admin","slug":"admin"}]', {}),
    "/xmlrpc.php": (200, "text/plain",
                    "XML-RPC server accepts POST requests only.", {}),
    "/readme.html": (200, "text/html",
                     "<h1>WordPress</h1><p>Version 6.4.2</p>", {}),
    "/robots.txt": (200, "text/plain",
                    "User-agent: *\nDisallow: /wp-admin/\n", {}),
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        status, ctype, body, extra = ROUTES.get(
            self.path, (404, "text/plain", "not found", {}))
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # keep demo output clean
        pass


if __name__ == "__main__":
    print("Demo WordPress-like site on http://127.0.0.1:8765 (Ctrl+C to stop)")
    HTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
