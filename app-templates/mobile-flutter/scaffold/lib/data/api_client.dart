import 'dart:convert';

import 'package:http/http.dart' as http;

/// The API's base URL comes from --dart-define=API_BASE_URL=... (see .env.example).
const apiBaseUrl = String.fromEnvironment('API_BASE_URL', defaultValue: 'http://localhost:18100');

/// The only HTTP client of the app: repositories use it, widgets never do.
class ApiClient {
  ApiClient({http.Client? client}) : _client = client ?? http.Client();
  final http.Client _client;

  Future<Map<String, dynamic>> getJson(String path) async {
    final res = await _client.get(Uri.parse('$apiBaseUrl$path'));
    if (res.statusCode >= 400) {
      throw Exception('GET $path: ${res.statusCode}');
    }
    return jsonDecode(res.body) as Map<String, dynamic>;
  }
}
