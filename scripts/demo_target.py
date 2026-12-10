import argparse
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def create_server(host='127.0.0.1', port=8766):
    orders = {}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, data):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == '/health':
                return self.reply(200, {'status': 'ok', 'service': 'independent-demo-target'})
            if self.headers.get('Authorization') != 'Bearer demo-token':
                return self.reply(401, {'error': 'unauthorized'})
            identifier = self.path.removeprefix('/orders/')
            with lock:
                order = orders.get(identifier)
                return self.reply(200, order) if order else self.reply(404, {'error': 'not found'})

        def do_POST(self):
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if length > 16384:
                    return self.reply(413, {'error': 'body too large'})
                data = json.loads(self.rfile.read(length)) if length else {}
            except (ValueError, json.JSONDecodeError):
                return self.reply(400, {'error': 'invalid JSON'})
            if self.path == '/login':
                return self.reply(200, {'token': 'demo-token'})
            if self.headers.get('Authorization') != 'Bearer demo-token':
                return self.reply(401, {'error': 'unauthorized'})
            with lock:
                if self.path == '/orders':
                    if not isinstance(data.get('total'), (float, int)) or data['total'] <= 0:
                        return self.reply(422, {'error': 'positive total required'})
                    identifier = uuid.uuid4().hex[:12]
                    orders[identifier] = {'id': identifier, 'total': data['total'], 'status': 'created'}
                    return self.reply(201, orders[identifier])
                if self.path.startswith('/orders/') and self.path.endswith('/pay'):
                    order = orders.get(self.path.split('/')[2])
                    if order:
                        order['status'] = 'paid'
                        return self.reply(200, order)
                return self.reply(404, {'error': 'not found'})

    return ThreadingHTTPServer((host, port), Handler)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Local test target, not a production application')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8766)
    options = parser.parse_args()
    server = create_server(options.host, options.port)
    print('Demo target: http://%s:%s' % (options.host, options.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
