import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:petrolpump_flutter/models/log_entry.dart';
import 'package:petrolpump_flutter/models/nozzle.dart';
import 'package:petrolpump_flutter/models/sales.dart';
import 'package:petrolpump_flutter/models/station.dart';
import 'package:petrolpump_flutter/models/tank_stock.dart';
import 'package:petrolpump_flutter/services/api_client.dart';
import 'package:petrolpump_flutter/state/app_session.dart';

import 'support/fake_api_server.dart';

void main() {
  group('ApiClient', () {
    test('login keeps the token and sends it with every later request', () async {
      final server = FakeApiServer();
      final api = server.api();
      final owner = await api.login(email: 'owner@parco.example', password: 'test-password');
      expect(owner!.name, 'Demo Owner');
      expect(owner.email, 'owner@parco.example');
      expect(api.isSignedIn, isTrue);
      expect(await api.stations(), hasLength(1)); // the fake server refuses requests without the token
    });

    test("the server's error sentence becomes the message", () async {
      final api = FakeApiServer().api();
      await expectLater(
        api.login(email: 'owner@parco.example', password: 'wrong'),
        throwsA(isA<ApiException>()
            .having((e) => e.message, 'message', 'Wrong email or password.')
            .having((e) => e.status, 'status', 401)),
      );
      expect(api.isSignedIn, isFalse);
    });

    test('an unreachable server gives a plain message, not a stack trace', () async {
      final api = ApiClient(
        client: MockClient((_) async => throw http.ClientException('Connection refused')),
        baseUrl: 'http://api.test',
      );
      await expectLater(
        api.login(email: 'a@b.co', password: 'x'),
        throwsA(isA<ApiException>().having((e) => e.message, 'message', contains("Can't reach the server"))),
      );
    });

    test('a reply that is not the expected JSON is reported, not crashed on', () async {
      final api = ApiClient(client: MockClient((_) async => http.Response('<html>proxy</html>', 200)), baseUrl: 'http://x');
      await expectLater(api.login(email: 'a@b.co', password: 'x'), throwsA(isA<ApiException>()));
      final wrongShape = ApiClient(client: MockClient((_) async => http.Response('{"token": 5}', 200)), baseUrl: 'http://x');
      await expectLater(wrongShape.login(email: 'a@b.co', password: 'x'), throwsA(isA<ApiException>()));
    });

    test('maps every JSON shape onto the app models', () async {
      final server = FakeApiServer();
      final api = server.api();
      await api.login(email: 'owner@parco.example', password: 'test-password');

      final station = (await api.stations()).single;
      expect(station.station.id, '3');
      expect(station.station.location, 'Pattoki, Punjab');
      expect(station.station.status, StationStatus.active);
      expect(station.station.tanks.single.capacity, 25000);
      expect(station.tanks.single.currentVolume, 7000);
      expect(station.pendingLitres, {'7': 2000.0});

      final nozzle = (await api.nozzles('3')).single;
      expect(nozzle.name, 'Pump 1 · Nozzle 1');
      expect(nozzle.status, NozzleStatus.dispensing);
      expect(nozzle.flowRate, 38);

      final log = (await api.vehicleLogs('3')).single;
      expect(log.litres, isNull);
      expect(log.status, LogStatus.pending);

      expect((await api.purchaseOrders('3')).single.status, PurchaseOrderStatus.pending);
      final weekly = await api.sales('3', SalesReportPeriod.weekly);
      expect(weekly, hasLength(7));
      expect(weekly.last.petrolL, 7000);
      expect(server.requests, contains('GET /stations/3/sales?period=weekly'));
    });

    test('logout ends the session on the server and forgets the token', () async {
      final server = FakeApiServer();
      final api = server.api();
      await api.login(email: 'owner@parco.example', password: 'test-password');
      await api.logout();
      expect(api.isSignedIn, isFalse);
      expect(server.requests.last, 'POST /auth/logout');
    });
  });

  group('AppSession with the server', () {
    test('signIn loads the stations and the first station\'s data', () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api());
      expect(session.usesServer, isTrue);
      await session.signIn(email: 'owner@parco.example', password: 'test-password');

      expect(session.owner!.name, 'Demo Owner');
      expect(session.currentStation!.name, 'Amir Filling, Pattoki');
      expect(session.hasDataFor('3'), isTrue);
      expect(session.tanksFor('3').single.currentVolume, 7000);
      expect(session.nozzlesFor('3').single.litres, 42.5);
      expect(session.purchaseOrdersFor('3').single.poNumber, 'PO-2026-0001');
      expect(session.logsFor('3'), hasLength(1));
      expect(session.salesFor('3', SalesReportPeriod.weekly), hasLength(7));
      expect(session.salesFor('3', SalesReportPeriod.today).single.label, 'Today');
      expect(session.pendingLitresFor('7'), 2000);
      // Nothing for a station the owner doesn't have.
      expect(session.tanksFor('999'), isEmpty);
      expect(session.salesFor('999', SalesReportPeriod.today), isEmpty);
      session.dispose();
    });

    test('a wrong password throws and leaves no one signed in', () async {
      final session = AppSession(api: FakeApiServer().api());
      await expectLater(session.signIn(email: 'owner@parco.example', password: 'nope'), throwsA(isA<ApiException>()));
      expect(session.isSignedIn, isFalse);
      session.dispose();
    });

    test("signInStation opens that one station, without the owner's email", () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api());
      // Typed with Urdu digits: sent to the server as plain "3".
      await session.signInStation(stationId: ' ۳ ', password: 'Station-Pass-3');

      expect(server.requests.first, 'POST /auth/station-login');
      expect(session.isStationSignIn, isTrue);
      expect(session.owner!.name, 'Demo Owner');
      expect(session.owner!.email, isEmpty);
      expect(session.stations.map((s) => s.id), ['3']);
      expect(session.currentStationId, '3');
      expect(session.hasDataFor('3'), isTrue);
      expect(session.tanksFor('3').single.currentVolume, 7000);

      // Signing out, then in as the owner, is an owner session again.
      session.signOut();
      expect(session.isStationSignIn, isFalse);
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      expect(session.isStationSignIn, isFalse);
      session.dispose();
    });

    test("a wrong station ID or password shows the server's message and signs no one in", () async {
      final session = AppSession(api: FakeApiServer().api());
      await expectLater(
        session.signInStation(stationId: '3', password: 'nope'),
        throwsA(isA<ApiException>()
            .having((e) => e.message, 'message', 'Wrong station ID or password.')
            .having((e) => e.status, 'status', 401)),
      );
      await expectLater(session.signInStation(stationId: '99', password: 'Station-Pass-3'), throwsA(isA<ApiException>()));
      expect(session.isSignedIn, isFalse);
      expect(session.isStationSignIn, isFalse);
      session.dispose();
    });

    test('a reorder goes to the server and the tank\'s pending litres and orders are reloaded', () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api());
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      final tank = session.tanksFor('3').single;

      final order = await session.placeReorder(stationId: '3', tank: tank, litres: 3000);
      expect(order!.poNumber, 'PO-2026-0002');
      expect(session.purchaseOrdersFor('3').first.poNumber, 'PO-2026-0002');
      expect(session.pendingLitresFor('7'), 5000);

      // The server's refusal comes back with its reason; nothing changes here.
      await expectLater(
        session.placeReorder(stationId: '3', tank: tank, litres: 20000),
        throwsA(isA<ApiException>().having((e) => e.message, 'message', startsWith('Only 16,000 L'))),
      );
      expect(session.purchaseOrdersFor('3'), hasLength(2));
      session.dispose();
    });

    test('a threshold is saved on the server and the tank reloaded', () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api());
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      expect(await session.setThreshold('7', 5000), isTrue);
      expect(server.threshold, 5000);
      expect(session.tanksFor('3').single.threshold, 5000);
      expect(session.tanksFor('3').single.health, TankHealth.healthy);
      session.dispose();
    });

    test('a station that fails to load reports why, and Retry loads it', () async {
      final server = FakeApiServer()..failStationData = true;
      final session = AppSession(api: server.api());
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      expect(session.hasDataFor('3'), isFalse);
      expect(session.loadErrorFor('3'), 'Something went wrong on the server.');

      server.failStationData = false;
      await session.refresh();
      expect(session.hasDataFor('3'), isTrue);
      expect(session.loadErrorFor('3'), isNull);
      session.dispose();
    });

    test('signOut forgets everything and ends the server session', () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api());
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      session.signOut();
      expect(session.isSignedIn, isFalse);
      expect(session.stations, isEmpty);
      expect(session.tanksFor('3'), isEmpty);
      await Future<void>.delayed(Duration.zero); // the logout request is sent in the background
      expect(server.requests.last, 'POST /auth/logout');
      session.dispose();
    });

    test('suspending a station sends its status; the tabs move to one that is active', () async {
      final server = FakeApiServer()..secondStation = true;
      final session = AppSession(api: server.api());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      expect(session.currentStationId, '3');

      await session.setStationSuspended('3', suspended: true);
      expect(server.lastStationPatch, {'status': 'suspended'});
      expect(server.requests, contains('PATCH /stations/3'));
      expect(session.stationById('3')!.status, StationStatus.suspended);
      expect(session.currentStationId, '4');

      // Now the only active station: refused before anything is sent.
      await expectLater(session.setStationSuspended('4', suspended: true), throwsA(isA<ApiException>()));
      expect(server.requests, isNot(contains('PATCH /stations/4')));

      await session.setStationSuspended('3', suspended: false);
      expect(server.lastStationPatch, {'status': 'active'});
      expect(session.stationById('3')!.status, StationStatus.active);
    });

    test('a sign-in starts on a station that is not suspended', () async {
      final server = FakeApiServer()
        ..secondStation = true
        ..statuses['3'] = 'suspended';
      final session = AppSession(api: server.api());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      expect(session.stationById('3')!.status, StationStatus.suspended);
      expect(session.currentStationId, '4');
    });
  });

  group('Two-step login', () {
    test('ApiClient: the password alone gives a ticket, not a session; the code finishes it', () async {
      final server = FakeApiServer()..twoStep = true;
      final api = server.api();
      expect(await api.login(email: 'owner@parco.example', password: 'test-password'), isNull);
      expect(api.isSignedIn, isFalse);
      expect(api.awaitingTwoStepCode, isTrue);

      // A wrong code is refused with the server's sentence, and another can be tried.
      await expectLater(
        api.loginWithCode('000000'),
        throwsA(isA<ApiException>()
            .having((e) => e.message, 'message', startsWith('Wrong code.'))
            .having((e) => e.status, 'status', 401)),
      );
      expect(api.awaitingTwoStepCode, isTrue);

      final owner = await api.loginWithCode(FakeApiServer.code);
      expect(owner.name, 'Demo Owner');
      expect(api.isSignedIn, isTrue);
      expect(api.awaitingTwoStepCode, isFalse);
      expect(await api.stations(), hasLength(1));
      expect(server.requests.where((r) => r == 'POST /auth/login/two-step'), hasLength(2));
    });

    test('ApiClient: going back forgets the ticket; a code without one asks for the password again', () async {
      final server = FakeApiServer()..twoStep = true;
      final api = server.api();
      await api.login(email: 'owner@parco.example', password: 'test-password');
      api.cancelTwoStep();
      expect(api.awaitingTwoStepCode, isFalse);
      final sent = server.requests.length;
      await expectLater(
        api.loginWithCode(FakeApiServer.code),
        throwsA(isA<ApiException>().having((e) => e.message, 'message', contains('Enter your email and password again'))),
      );
      expect(server.requests, hasLength(sent)); // nothing was sent
    });

    test('ApiClient: turning it on takes a code from the phone; turning it off takes the password too', () async {
      final server = FakeApiServer();
      final api = server.api();
      await api.login(email: 'owner@parco.example', password: 'test-password');
      expect(await api.twoStepEnabled(), isFalse);

      final setup = await api.startTwoStepSetup();
      expect(setup.secret, 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP');
      expect(setup.otpauthUri, startsWith('otpauth://totp/'));
      await expectLater(
        api.enableTwoStep('111111'),
        throwsA(isA<ApiException>().having((e) => e.status, 'status', 422)),
      );
      await api.enableTwoStep(FakeApiServer.code);
      expect(await api.twoStepEnabled(), isTrue);

      // A wrong password is the server's 401 "Wrong password.", not a lost session.
      await expectLater(
        api.disableTwoStep(password: 'nope', code: FakeApiServer.code),
        throwsA(isA<ApiException>().having((e) => e.message, 'message', 'Wrong password.')),
      );
      expect(api.isSignedIn, isTrue);
      await api.disableTwoStep(password: 'test-password', code: FakeApiServer.code);
      expect(await api.twoStepEnabled(), isFalse);
    });

    test('AppSession: signIn waits for the code, then signInWithCode loads the account', () async {
      final server = FakeApiServer()..twoStep = true;
      final session = AppSession(api: server.api());
      var notified = 0;
      session.addListener(() => notified++);

      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      expect(session.isSignedIn, isFalse);
      expect(session.awaitingTwoStepCode, isTrue);
      expect(notified, greaterThan(0));
      expect(server.requests, isNot(contains('GET /stations')));

      await expectLater(session.signInWithCode('999999'), throwsA(isA<ApiException>()));
      expect(session.isSignedIn, isFalse);
      expect(session.awaitingTwoStepCode, isTrue);

      // Typed with a space and Urdu digits: sent as plain "123456".
      await session.signInWithCode('۱۲۳ ۴۵۶');
      expect(session.isSignedIn, isTrue);
      expect(session.awaitingTwoStepCode, isFalse);
      expect(session.currentStation!.name, 'Amir Filling, Pattoki');
      expect(session.hasDataFor('3'), isTrue);
      session.dispose();
    });

    test('AppSession: going back, or signing out, forgets a sign-in that waits for its code', () async {
      final server = FakeApiServer()..twoStep = true;
      final session = AppSession(api: server.api());
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      session.cancelTwoStep();
      expect(session.awaitingTwoStepCode, isFalse);

      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      session.signOut();
      expect(session.awaitingTwoStepCode, isFalse);
      session.dispose();
    });

    test("AppSession: the settings go to the server; the demo data has none", () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api());
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      expect(await session.twoStepEnabled(), isFalse);
      await session.startTwoStepSetup();
      await session.enableTwoStep('123 456');
      expect(server.twoStep, isTrue);
      await session.disableTwoStep(password: 'test-password', code: '123456');
      expect(server.twoStep, isFalse);
      session.dispose();

      final demo = AppSession()..signInDemo(email: 'owner@parco.example');
      await expectLater(demo.twoStepEnabled(), throwsA(isA<ApiException>()));
      expect(demo.awaitingTwoStepCode, isFalse);
      demo.dispose();
    });
  });

  group('Server address', () {
    test('ApiClient: useServerAddress sends every request to that server, null goes back', () async {
      final server = FakeApiServer();
      final api = server.api();
      api.useServerAddress('https://abroad.trycloudflare.com');
      expect(api.baseUrl, 'https://abroad.trycloudflare.com');
      await api.login(email: 'owner@parco.example', password: 'test-password');
      await api.stations();
      expect(server.origins, everyElement('https://abroad.trycloudflare.com'));

      api.useServerAddress(null);
      expect(api.baseUrl, defaultApiBaseUrl());
    });

    test('AppSession: a saved address is used at start-up', () async {
      final store = MemoryAddressStore('https://saved.trycloudflare.com');
      final server = FakeApiServer();
      final session = AppSession(api: server.api(), addressStore: store);
      expect(session.serverAddress, 'http://api.test');
      expect(session.hasSavedServerAddress, isFalse);

      await session.loadServerAddress();
      expect(session.serverAddress, 'https://saved.trycloudflare.com');
      expect(session.hasSavedServerAddress, isTrue);
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      expect(server.origins.toSet(), {'https://saved.trycloudflare.com'});
      session.dispose();
    });

    test('AppSession: a broken saved address is ignored', () async {
      final session = AppSession(api: FakeApiServer().api(), addressStore: MemoryAddressStore('not an address'));
      await session.loadServerAddress();
      expect(session.serverAddress, 'http://api.test');
      expect(session.hasSavedServerAddress, isFalse);
      session.dispose();
    });

    test('AppSession: setServerAddress checks, tidies and saves it; null goes back to the default', () async {
      final store = MemoryAddressStore();
      final session = AppSession(api: FakeApiServer().api(), addressStore: store);
      expect(session.canChangeServer, isTrue);

      expect(await session.setServerAddress('trycloudflare.com'), isFalse); // no https://
      expect(await session.setServerAddress('https://x.trycloudflare.com/stations'), isFalse); // a path
      expect(store.saves, 0);

      expect(await session.setServerAddress('  https://Abroad.TryCloudflare.com/  '), isTrue);
      expect(session.serverAddress, 'https://abroad.trycloudflare.com');
      expect(store.saved, 'https://abroad.trycloudflare.com');

      expect(await session.setServerAddress(null), isTrue);
      expect(session.serverAddress, defaultApiBaseUrl());
      expect(session.hasSavedServerAddress, isFalse);
      expect(store.saved, isNull);
      session.dispose();
    });

    test("AppSession: the server can't change while signed in, nor on demo data", () async {
      final store = MemoryAddressStore();
      final session = AppSession(api: FakeApiServer().api(), addressStore: store);
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      expect(session.canChangeServer, isFalse);
      expect(await session.setServerAddress('https://other.trycloudflare.com'), isFalse);
      expect(session.serverAddress, 'http://api.test');
      session.dispose();

      final demo = AppSession(addressStore: store);
      expect(demo.canChangeServer, isFalse);
      expect(demo.serverAddress, isNull);
      expect(await demo.setServerAddress('https://other.trycloudflare.com'), isFalse);
      expect(store.saves, 0);
      demo.dispose();
    });

    test('a slow start-up load never undoes an address chosen meanwhile', () async {
      final store = MemoryAddressStore('https://old.trycloudflare.com');
      final session = AppSession(api: FakeApiServer().api(), addressStore: store);
      final loading = session.loadServerAddress();
      await session.setServerAddress('https://new.trycloudflare.com');
      await loading;
      expect(session.serverAddress, 'https://new.trycloudflare.com');
      session.dispose();
    });
  });
}
