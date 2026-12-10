import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// The sign-in kept on this device when the owner ticks Remember me on
/// Login: the session's token and the server it belongs to, so the next
/// start of the app goes straight to the owner's stations
/// (AppSession.resumeSavedSession). It lasts as long as the server keeps
/// the session (7 days), and Log Out forgets it.
///
/// The token opens the owner's account, so it lives in the device's secure
/// storage (Android Keystore, the iOS Keychain, Windows' protected data),
/// never in ordinary app files. Where that isn't available (a widget test,
/// say), nothing is kept and the owner simply signs in again.
class SessionStore {
  const SessionStore();

  static const _storage = FlutterSecureStorage();
  static const _tokenKey = 'parco_session_token';
  static const _serverKey = 'parco_session_server';

  Future<({String token, String server})?> load() async {
    try {
      final token = await _storage.read(key: _tokenKey);
      final server = await _storage.read(key: _serverKey);
      if (token == null || token.isEmpty || server == null || server.isEmpty) return null;
      return (token: token, server: server);
    } catch (_) {
      return null;
    }
  }

  Future<void> save({required String token, required String server}) async {
    try {
      await _storage.write(key: _tokenKey, value: token);
      await _storage.write(key: _serverKey, value: server);
    } catch (_) {
      // Not kept: the owner signs in again next time.
    }
  }

  Future<void> clear() async {
    try {
      await _storage.delete(key: _tokenKey);
      await _storage.delete(key: _serverKey);
    } catch (_) {
      // Nothing was kept, or the storage isn't there: nothing to forget.
    }
  }
}
