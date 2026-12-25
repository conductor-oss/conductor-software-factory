import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_appauth/flutter_appauth.dart';

class NativeLogin extends StatefulWidget {
  const NativeLogin({super.key, required this.child});
  final Widget child;

  @override
  State<NativeLogin> createState() => _NativeLoginState();
}

class _NativeLoginState extends State<NativeLogin> {
  String message = 'Sign in to open your app.';
  bool pending = false;
  bool signedIn = false;
  Timer? expiry;

  Future<void> signIn() async {
    const issuer = String.fromEnvironment('OIDC_ISSUER');
    const client = String.fromEnvironment('OIDC_CLIENT_ID');
    if (!issuer.startsWith('https://') || client.isEmpty) {
      setState(() => message = 'Configure the native OIDC client in auth_config.md.');
      return;
    }
    setState(() => pending = true);
    try {
      final result = await const FlutterAppAuth().authorizeAndExchangeCode(
        AuthorizationTokenRequest(client, 'com.example.factoryapp:/callback',
            issuer: issuer, scopes: ['openid', 'profile', 'email']),
      );
      final lifetime = result.accessTokenExpirationDateTime?.difference(DateTime.now());
      if (result.idToken == null || lifetime == null || lifetime <= Duration.zero) {
        throw StateError('No active session');
      }
      if (!mounted) return;
      setState(() => signedIn = true);
      expiry = Timer(lifetime, () => setState(() => signedIn = false));
    } catch (_) {
      if (mounted) setState(() => message = 'Sign-in did not finish. Try again.');
    } finally {
      if (mounted) setState(() => pending = false);
    }
  }

  @override
  void dispose() {
    expiry?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => signedIn ? widget.child : MaterialApp(
    home: Scaffold(body: Center(child: Column(mainAxisSize: MainAxisSize.min, children: [
      Text(message),
      FilledButton(onPressed: pending ? null : signIn, child: const Text('Sign in')),
    ]))),
  );
}
