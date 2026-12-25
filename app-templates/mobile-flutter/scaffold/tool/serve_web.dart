// Serves the web build (build/web) on 127.0.0.1:WEB_PORT for ./start.sh: the files as they are, and index.html for
// any path that is not a file (the app routes itself). Only dart:io, so it runs wherever Flutter does.
import 'dart:io';

const _types = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript',
  '.mjs': 'text/javascript',
  '.json': 'application/json',
  '.css': 'text/css',
  '.wasm': 'application/wasm',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.svg': 'image/svg+xml',
  '.otf': 'font/otf',
  '.ttf': 'font/ttf',
};

Future<void> main() async {
  final port = int.parse(Platform.environment['WEB_PORT'] ?? '18150');
  final root = Directory('build/web').absolute.path;
  final server = await HttpServer.bind(InternetAddress.loopbackIPv4, port);
  stdout.writeln('serving $root on http://127.0.0.1:$port');
  await for (final req in server) {
    final rel = Uri.decodeComponent(req.uri.path);
    if (rel.contains('..')) {
      req.response.statusCode = HttpStatus.badRequest;
      await req.response.close();
      continue;
    }
    var file = File('$root${rel.endsWith('/') ? '${rel}index.html' : rel}');
    if (!file.existsSync()) file = File('$root/index.html');
    final dot = file.path.lastIndexOf('.');
    final type = _types[dot < 0 ? '' : file.path.substring(dot)] ?? 'application/octet-stream';
    req.response.headers.set(HttpHeaders.contentTypeHeader, type);
    await req.response.addStream(file.openRead());
    await req.response.close();
  }
}
