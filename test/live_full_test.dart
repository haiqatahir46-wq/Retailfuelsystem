import 'dart:math';

import 'package:flutter_test/flutter_test.dart';
import 'package:petrolpump_flutter/models/delivery_vehicle.dart';
import 'package:petrolpump_flutter/models/log_entry.dart';
import 'package:petrolpump_flutter/models/sales.dart';
import 'package:petrolpump_flutter/models/station.dart';
import 'package:petrolpump_flutter/services/api_client.dart';
import 'package:petrolpump_flutter/state/app_session.dart';

import 'support/fake_api_server.dart' show MemorySessionStore;

/// Every change the app can send, through the app's own AppSession and
/// ApiClient, against the real running server and database:
///
///   flutter test test/live_full_test.dart --dart-define=LIVE_API=http://localhost:8080
///
/// It signs up a temporary owner, [_email], and works as them. Remove that
/// owner before and after with, from C:\Flutter\parco_fuel_backend:
///
///   .\.venv\Scripts\python.exe -m app.remove_test_owner app-live-test@example.com
///
/// Skipped unless LIVE_API is set, so the normal test run never needs the
/// network.
const _liveApi = String.fromEnvironment('LIVE_API');
const _email = String.fromEnvironment('LIVE_OWNER_EMAIL', defaultValue: 'app-live-test@example.com');
const _password = 'live-test-1';

Future<void> _waitForLoad(AppSession session, String stationId) async {
  for (var i = 0; i < 200 && session.isLoading(stationId); i++) {
    await Future<void>.delayed(const Duration(milliseconds: 50));
  }
}

Matcher _refusedWith(Matcher message, {int? status}) => throwsA(isA<ApiException>()
    .having((e) => e.message, 'message', message)
    .having((e) => e.status, 'status', status ?? anything));

void main() {
  test(
    'every change the app makes is accepted, stored and read back by the real server',
    () async {
      final session = AppSession(api: ApiClient(baseUrl: _liveApi));
      addTearDown(session.dispose);

      // Signup screen: the owner and their stations.
      await session.signUp(usernameOrEmail: _email, password: _password, stationName: 'Live Test Station', stationCount: 2);
      expect(session.isSignedIn, isTrue);
      expect(session.owner!.email, _email);
      // Profile's age: the server says the account was made today. It counts
      // days in station time (Pakistan), so on a PC in another time zone
      // its "today" can be a day either side of the PC's.
      final now = DateTime.now();
      final made = session.owner!.since!;
      expect(made.difference(DateTime(now.year, now.month, now.day)).inDays.abs(), lessThanOrEqualTo(1));
      expect(session.stations.map((s) => s.name), ['Live Test Station', 'Station 2']);
      expect(session.stations.last.status, StationStatus.pending);
      expect(session.staff, isEmpty);
      final first = session.currentStationId!;
      expect(session.hasDataFor(first), isTrue, reason: session.loadErrorFor(first));
      expect(session.tanksFor(first), isEmpty); // no tanks until set up

      // Add Station: tanks and nozzles from the counts and capacities.
      final added = (await session.addStation(
        name: 'Live Pumps',
        location: 'Lahore',
        nozzleCounts: const {'Petrol': 2, 'Diesel': 1, 'Hi-Octane': 0},
        capacities: const {'Petrol': 20000, 'Diesel': 15000, 'Hi-Octane': 0},
      ))!;
      expect(added.tanks.map((t) => t.fuelName), ['Petrol', 'Diesel']);
      expect(added.nozzles, hasLength(3));

      // Select Station: every tab's data for it.
      session.selectStation(added.id);
      await _waitForLoad(session, added.id);
      expect(session.hasDataFor(added.id), isTrue, reason: session.loadErrorFor(added.id));
      final petrol = session.tanksFor(added.id).firstWhere((t) => t.fuelName == 'Petrol');
      expect((petrol.capacity, petrol.currentVolume, petrol.threshold), (20000, 0, 5000)); // threshold: a quarter
      expect(session.salesFor(added.id, SalesReportPeriod.weekly), hasLength(7));
      expect(session.salesFor(added.id, SalesReportPeriod.monthly), hasLength(4));
      expect(session.salesFor(added.id, SalesReportPeriod.yearly), hasLength(12));
      // Revenue as the server recorded it, not worked out from fixed prices.
      expect(session.salesFor(added.id, SalesReportPeriod.weekly).every((r) => r.petrolRs != null), isTrue);
      expect(session.purchaseOrdersFor(added.id), isEmpty);
      expect(session.logsFor(added.id), isEmpty);

      // Select Station's pencil: the location.
      await session.updateStationLocation(added.id, 'Model Town, Lahore, Pakistan');
      expect(session.stationById(added.id)!.location, 'Model Town, Lahore, Pakistan');

      // Threshold.
      expect(await session.setThreshold(petrol.id, 6000), isTrue);
      expect(session.tanksFor(added.id).firstWhere((t) => t.id == petrol.id).threshold, 6000);
      await expectLater(session.setThreshold(petrol.id, 25000),
          _refusedWith(equals("Can't be more than the tank holds (20,000 L)."), status: 422));

      // Create Reorder: the order, and its litres counted as on order.
      final order = (await session.placeReorder(stationId: added.id, tank: petrol, litres: 1500.5))!;
      expect(order.poNumber, startsWith('PO-'));
      expect(session.purchaseOrdersFor(added.id).first.poNumber, order.poNumber);
      expect(session.pendingLitresFor(petrol.id), 1500.5);
      await expectLater(session.placeReorder(stationId: added.id, tank: petrol, litres: 19000),
          _refusedWith(startsWith('Only 18,499 L of space left'), status: 422));

      // Logs tab: Save Log, priced by the server.
      final petrolNozzle = session.nozzlesFor(added.id).firstWhere((n) => n.fuelName == 'Petrol');
      final log = NewVehicleLog(
        vehicle: DeliveryVehicle.self,
        fuelType: 'Petrol',
        nozzleId: petrolNozzle.id,
        litres: 25.4,
        status: LogStatus.completed,
      );
      final entry = (await session.addVehicleLog(stationId: added.id, log: log))!;
      expect((entry.fuelType, entry.litres, entry.status), ('Petrol', 25.4, LogStatus.completed));
      expect(session.logsFor(added.id).first.litres, 25.4);
      await expectLater(
        session.addVehicleLog(
          stationId: added.id,
          log: NewVehicleLog(
            vehicle: DeliveryVehicle.carriage,
            fuelType: 'Diesel',
            nozzleId: petrolNozzle.id,
            litres: 10,
            status: LogStatus.pending,
          ),
        ),
        _refusedWith(equals('That nozzle pumps Petrol, not Diesel.'), status: 422),
      );

      // Staff: the CNIC and email go too; the same CNIC typed another way is the same person.
      final digits = List.generate(12, (_) => Random.secure().nextInt(10)).join();
      final cnic = '9$digits';
      final member = (await session.addStaff(
        name: 'Live Tester',
        role: 'Attendant',
        phone: '0300 1234567',
        cnic: cnic,
        email: 'live-staff@example.com',
      ))!;
      expect(member.name, 'Live Tester');
      expect(session.staff.map((s) => s.name), ['Live Tester']);
      await expectLater(
        session.addStaff(
          name: 'Someone Else',
          role: 'Attendant',
          phone: '0300 7654321',
          cnic: '${cnic.substring(0, 5)}-${cnic.substring(5, 12)}-${cnic.substring(12)}',
        ),
        _refusedWith(equals('A staff member with this CNIC is already registered.'), status: 409),
      );

      // Profile -> Two-step login: off, and set-up gives the authenticator's link.
      expect(await session.twoStepEnabled(), isFalse);
      final setup = await session.startTwoStepSetup();
      expect(setup.secret, hasLength(32));
      expect(setup.otpauthUri, startsWith('otpauth://totp/'));

      // Retry / the 60-second refresh.
      await session.refresh();
      expect(session.hasDataFor(added.id), isTrue);

      // Log Out, then back in: everything above was stored in the database.
      session.signOut();
      expect(session.isSignedIn, isFalse);
      await expectLater(session.signIn(email: _email, password: 'not-it'),
          _refusedWith(equals('Wrong email or password.'), status: 401));
      await session.signIn(email: _email.toUpperCase(), password: _password); // any capitals
      expect(session.stations, hasLength(3));
      expect(session.staff.map((s) => s.name), ['Live Tester']);
      session.selectStation(added.id);
      await _waitForLoad(session, added.id);
      expect(session.stationById(added.id)!.location, 'Model Town, Lahore, Pakistan');
      expect(session.tanksFor(added.id).firstWhere((t) => t.id == petrol.id).threshold, 6000);
      expect(session.purchaseOrdersFor(added.id).map((o) => o.poNumber), [order.poNumber]);
      expect(session.logsFor(added.id).map((l) => l.litres), [25.4]);
      session.signOut();

      // Remember me: a sign-in kept on the device opens the account again
      // on the next start, with no password; Log Out ends it.
      final kept = MemorySessionStore();
      final remembered = AppSession(api: ApiClient(baseUrl: _liveApi), sessionStore: kept)..keepSignedIn = true;
      addTearDown(remembered.dispose);
      await remembered.signIn(email: _email, password: _password);
      await Future<void>.delayed(Duration.zero); // kept in the background
      final keptSignIn = kept.kept;
      expect(keptSignIn, isNotNull);
      final reopened = AppSession(api: ApiClient(baseUrl: _liveApi), sessionStore: kept);
      addTearDown(reopened.dispose);
      expect(await reopened.resumeSavedSession(), isTrue);
      expect(reopened.owner!.email, _email);
      expect(reopened.stations, hasLength(3));
      reopened.signOut();
      await Future<void>.delayed(const Duration(milliseconds: 500)); // the logout is sent in the background
      expect(kept.kept, isNull);
      // The same kept sign-in again, now that the server has ended it: not used.
      final ended = AppSession(api: ApiClient(baseUrl: _liveApi), sessionStore: MemorySessionStore(keptSignIn));
      addTearDown(ended.dispose);
      expect(await ended.resumeSavedSession(), isFalse);
      expect(ended.isSignedIn, isFalse);
    },
    skip: _liveApi.isEmpty ? 'Set --dart-define=LIVE_API=<server URL> with the server running' : false,
    timeout: const Timeout(Duration(minutes: 2)),
  );
}
