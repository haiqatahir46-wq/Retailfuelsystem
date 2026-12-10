import 'package:shared_preferences/shared_preferences.dart';

/// Remembers, on this device, the server address typed on the login screen
/// (such as the https:// address of the PARCO server's secure tunnel), so the
/// app uses it again the next time it starts.
class ServerAddressStore {
  const ServerAddressStore();

  static const _key = 'server_address';

  /// The saved address, or null when none was saved (or this device can't
  /// keep one, as in a widget test without the plugin).
  Future<String?> load() async {
    try {
      return (await SharedPreferences.getInstance()).getString(_key);
    } catch (_) {
      return null;
    }
  }

  /// Saves [address]; null forgets it, so the app goes back to its default.
  Future<void> save(String? address) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      if (address == null) {
        await prefs.remove(_key);
      } else {
        await prefs.setString(_key, address);
      }
    } catch (_) {
      // Not saved: the address still applies until the app closes.
    }
  }
}
