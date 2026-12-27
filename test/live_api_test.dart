import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:petrolpump_flutter/models/sales.dart';
import 'package:petrolpump_flutter/services/api_client.dart';
import 'package:petrolpump_flutter/state/app_session.dart';

/// The running API server to test against, e.g.
///   flutter test test/live_api_test.dart --dart-define=LIVE_API=http://localhost:8080
/// with the backend running (`start_server.bat` in C:\Flutter\petrolpump_flutter\backend)
/// and the demo data loaded (`.venv\Scripts\python.exe -m app.migrate --seed`
/// there). Skipped otherwise, so the normal
/// test run never needs the network.
const _liveApi = String.fromEnvironment('LIVE_API');

/// The first station's own password, as `python -m app.station_password <id>`
/// (or Postman's Test 35) set it: --dart-define=STATION_PASSWORD=... The
/// station sign-in test is skipped without it. This test only reads it:
/// setting it would sign that station's devices out.
const _stationPassword = String.fromEnvironment('STATION_PASSWORD');

/// The demo owner's login: --dart-define=LIVE_EMAIL=... and LIVE_PASSWORD=...,
/// or else the "Sign in as:" line at the top of backend/seed/demo.sql, which
/// is kept on the owner's PC only (not in the repository).
(String, String) _demoLogin() {
  const email = String.fromEnvironment('LIVE_EMAIL');
  const password = String.fromEnvironment('LIVE_PASSWORD');
  if (email.isNotEmpty && password.isNotEmpty) return (email, password);
  final seed = File('backend/seed/demo.sql');
  final found = seed.existsSync()
      ? RegExp(r'Sign in as:\s*(\S+)\s*/\s*(\S+)').firstMatch(seed.readAsStringSync())
      : null;
  if (found == null) {
    fail('Set --dart-define=LIVE_EMAIL=... and LIVE_PASSWORD=... (backend/seed/demo.sql, '
        'which holds the demo login, is not on this PC).');
  }
  return (found.group(1)!, found.group(2)!);
}

void main() {
  test(
    'signs in to the real server and loads what every tab shows',
    () async {
      final (email, password) = _demoLogin();
      final session = AppSession(api: ApiClient(baseUrl: _liveApi));
      addTearDown(session.dispose);
      await session.signIn(email: email, password: password);

      expect(session.owner!.email, email);
      expect(session.stations.map((s) => s.name), contains('Amir Filling, Pattoki'));
      final id = session.currentStationId!;
      expect(session.hasDataFor(id), isTrue, reason: session.loadErrorFor(id));

      final tanks = session.tanksFor(id);
      expect(tanks.map((t) => t.fuelName), ['Petrol', 'Diesel', 'Hi-Octane']);
      expect(tanks.every((t) => t.currentVolume >= 0 && t.currentVolume <= t.capacity), isTrue);
      expect(session.nozzlesFor(id), isNotEmpty);
      expect(session.purchaseOrdersFor(id), isNotEmpty);
      final weekly = session.salesFor(id, SalesReportPeriod.weekly);
      expect(weekly, hasLength(7));
      // The last weekly row is today: the Dashboard's trend ends on Revenue Today.
      final today = PeriodSales.sum(session.salesFor(id, SalesReportPeriod.today));
      expect(weekly.last.totalLitres, closeTo(today.totalLitres, 0.01));

      // Switching station loads that station's own figures.
      final other = session.stations.firstWhere((s) => s.id != id);
      session.selectStation(other.id);
      while (session.isLoading(other.id)) {
        await Future<void>.delayed(const Duration(milliseconds: 50));
      }
      expect(session.hasDataFor(other.id), isTrue, reason: session.loadErrorFor(other.id));
      expect(session.tanksFor(other.id).map((t) => t.id).toSet().intersection(tanks.map((t) => t.id).toSet()), isEmpty);
    },
    skip: _liveApi.isEmpty ? 'Set --dart-define=LIVE_API=<server URL> with the server running' : false,
    timeout: const Timeout(Duration(minutes: 1)),
  );

  test(
    "signs in with a station's own ID and password and sees that station only",
    () async {
      final (email, password) = _demoLogin();
      final owner = AppSession(api: ApiClient(baseUrl: _liveApi));
      addTearDown(owner.dispose);
      await owner.signIn(email: email, password: password);
      expect(owner.stations.length, greaterThan(1));
      final stationId = owner.stations.first.id;
      owner.signOut();

      // A wrong password first: the right one then clears the count.
      final session = AppSession(api: ApiClient(baseUrl: _liveApi));
      addTearDown(session.dispose);
      await expectLater(
        session.signInStation(stationId: stationId, password: 'not-the-password'),
        throwsA(isA<ApiException>().having((e) => e.message, 'message', 'Wrong station ID or password.')),
      );
      await session.signInStation(stationId: stationId, password: _stationPassword);

      expect(session.isStationSignIn, isTrue);
      expect(session.stations.map((s) => s.id), [stationId]);
      expect(session.owner!.email, isEmpty);
      expect(session.hasDataFor(stationId), isTrue, reason: session.loadErrorFor(stationId));
      expect(session.tanksFor(stationId).map((t) => t.fuelName), ['Petrol', 'Diesel', 'Hi-Octane']);
      expect(session.nozzlesFor(stationId), isNotEmpty);
      expect(session.salesFor(stationId, SalesReportPeriod.weekly), hasLength(7));
      session.signOut();
    },
    skip: _liveApi.isEmpty
        ? 'Set --dart-define=LIVE_API=<server URL> with the server running'
        : _stationPassword.isEmpty
            ? "Set --dart-define=STATION_PASSWORD=<the first station's password>"
            : false,
    timeout: const Timeout(Duration(minutes: 1)),
  );
}
