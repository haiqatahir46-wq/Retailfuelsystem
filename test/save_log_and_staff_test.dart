import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:petrolpump_flutter/models/delivery_vehicle.dart';
import 'package:petrolpump_flutter/models/log_entry.dart';
import 'package:petrolpump_flutter/navigation/main_tabs_flow.dart';
import 'package:petrolpump_flutter/services/api_client.dart';
import 'package:petrolpump_flutter/state/app_session.dart';
import 'package:petrolpump_flutter/widgets/app_text_field.dart';

import 'support/fake_api_server.dart';

/// The Logs tab's Save Log and the staff form's CNIC and email, which the
/// app now sends to the server (`POST /stations/{id}/vehicle-logs`, `POST
/// /staff`): against the fake server, and on the demo data.

const _petrolLog = NewVehicleLog(
  vehicle: DeliveryVehicle.self,
  fuelType: 'Petrol',
  nozzleId: '21',
  litres: 25.4,
  status: LogStatus.completed,
);

Finder _field(String label) =>
    find.descendant(of: find.widgetWithText(AppTextField, label), matching: find.byType(EditableText));

/// Opens the Logs tab and fills its form: Self, [fuel], [nozzleName], [litres].
Future<void> _fillLog(WidgetTester tester, {required String fuel, required String nozzleName, String litres = '25.4'}) async {
  await tester.tap(find.text('Logs'));
  await tester.pumpAndSettle();
  final dropdowns = find.byWidgetPredicate((w) => w is DropdownButtonFormField);
  Future<void> choose(int dropdown, String option) async {
    await tester.tap(dropdowns.at(dropdown));
    await tester.pumpAndSettle();
    await tester.tap(find.text(option).last);
    await tester.pumpAndSettle();
  }

  await choose(0, 'Self');
  await choose(1, fuel);
  await choose(2, nozzleName);
  await tester.enterText(_field('Litres Dispensed (L)'), litres);
}

Future<void> _tapSaveLog(WidgetTester tester) async {
  await tester.ensureVisible(find.text('Save Log'));
  await tester.tap(find.text('Save Log'));
  await tester.pumpAndSettle();
}

void _useTallSurface(WidgetTester tester) {
  tester.view.physicalSize = const Size(1200, 2600);
  tester.view.devicePixelRatio = 2;
  addTearDown(tester.view.reset);
}

void main() {
  group('Save Log with the server', () {
    test('ApiClient sends the entry; the server works out the amount', () async {
      final server = FakeApiServer();
      final api = server.api();
      await api.login(email: 'owner@parco.example', password: 'demo1234');

      final entry = await api.addVehicleLog('3', _petrolLog);
      expect(server.lastLogBody, {
        'vehicle': 'self',
        'fuelType': 'Petrol',
        'nozzleId': '21',
        'litres': 25.4,
        'status': 'completed',
      });
      expect(server.requests.last, 'POST /stations/3/vehicle-logs');
      expect((entry.vehicle, entry.fuelType, entry.litres, entry.status),
          (DeliveryVehicle.self, 'Petrol', 25.4, LogStatus.completed));

      await api.addVehicleLog(
        '3',
        const NewVehicleLog(
          vehicle: DeliveryVehicle.carriage,
          fuelType: 'Petrol',
          nozzleId: '21',
          litres: 10,
          status: LogStatus.pending,
        ),
      );
      expect(server.lastLogBody!['vehicle'], 'carriage');
      expect(server.lastLogBody!['status'], 'pending');
    });

    test('AppSession puts the new entry at the top of the station log', () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'demo1234');
      expect(session.logsFor('3'), hasLength(1));

      final added = await session.addVehicleLog(stationId: '3', log: _petrolLog);
      expect(added!.litres, 25.4);
      expect(session.logsFor('3'), hasLength(2));
      expect(session.logsFor('3').first.litres, 25.4);
      // A station the owner doesn't have: nothing is sent.
      final sent = server.requests.length;
      expect(await session.addVehicleLog(stationId: '999', log: _petrolLog), isNull);
      expect(server.requests, hasLength(sent));
    });

    test("a refusal comes back with the server's reason, and nothing is added", () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'demo1234');

      const otherNozzle = NewVehicleLog(
        vehicle: DeliveryVehicle.self,
        fuelType: 'Petrol',
        nozzleId: '99',
        litres: 5,
        status: LogStatus.completed,
      );
      await expectLater(
        session.addVehicleLog(stationId: '3', log: otherNozzle),
        throwsA(isA<ApiException>()
            .having((e) => e.message, 'message', 'Nozzle not found.')
            .having((e) => e.status, 'status', 404)),
      );
      expect(session.logsFor('3'), hasLength(1));
    });
  });

  group('Save Log on the demo data', () {
    test('the entry is kept for the app run, newest first, and forgotten on sign-out', () async {
      final session = AppSession()..signInDemo(email: 'owner@example.com');
      addTearDown(session.dispose);
      final id = session.currentStationId!;
      final other = session.stations.firstWhere((s) => s.id != id).id;
      final nozzle = session.nozzlesFor(id).first;
      final before = session.logsFor(id).length;
      final otherBefore = session.logsFor(other).length;

      final entry = await session.addVehicleLog(
        stationId: id,
        log: NewVehicleLog(
          vehicle: DeliveryVehicle.carriage,
          fuelType: nozzle.fuelName,
          nozzleId: nozzle.id,
          litres: 120,
          status: LogStatus.pending,
        ),
      );
      expect(session.logsFor(id).first, same(entry));
      expect(session.logsFor(id), hasLength(before + 1));
      expect(session.logsFor(other), hasLength(otherBefore)); // never another station's

      session.signOut();
      session.signInDemo(email: 'owner@example.com');
      expect(session.logsFor(id), hasLength(before));
    });
  });

  group('The Logs tab', () {
    testWidgets('Save Log saves the entry, empties the form and lists it first', (tester) async {
      _useTallSurface(tester);
      final session = AppSession()..signInDemo(email: 'owner@example.com');
      addTearDown(session.dispose);
      final id = session.currentStationId!;
      final nozzle = session.nozzlesFor(id).firstWhere((n) => n.fuelName == 'Petrol');
      final before = session.logsFor(id).length;
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: MainTabsFlow())));
      await tester.pumpAndSettle();

      await _fillLog(tester, fuel: 'Petrol', nozzleName: nozzle.name);
      await _tapSaveLog(tester);
      expect(find.text('Log saved: Petrol at ${nozzle.name}'), findsOneWidget);
      expect(find.text("Saving logs isn't available yet."), findsNothing);
      expect(tester.widget<EditableText>(_field('Litres Dispensed (L)')).controller.text, isEmpty);
      expect(session.logsFor(id), hasLength(before + 1));
      expect(session.logsFor(id).first.litres, 25.4);
      expect(session.logsFor(id).first.status, LogStatus.completed); // no status chosen: Completed
    });

    testWidgets('with the server, a refusal shows its reason and keeps what was typed', (tester) async {
      _useTallSurface(tester);
      final server = FakeApiServer();
      final session = AppSession(api: server.api(), addressStore: MemoryAddressStore());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'demo1234');
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: MainTabsFlow())));
      await tester.pumpAndSettle();

      server.refuseLogWith = 'That nozzle pumps Diesel, not Petrol.';
      await _fillLog(tester, fuel: 'Petrol', nozzleName: 'Pump 1 · Nozzle 1');
      await _tapSaveLog(tester);
      expect(find.text('That nozzle pumps Diesel, not Petrol.'), findsOneWidget);
      expect(tester.widget<EditableText>(_field('Litres Dispensed (L)')).controller.text, '25.4');
      expect(session.logsFor('3'), hasLength(1));

      // Accepted this time: the server's entry tops Recent Entries.
      server.refuseLogWith = null;
      await _tapSaveLog(tester);
      expect(find.text('Log saved: Petrol at Pump 1 · Nozzle 1'), findsOneWidget);
      expect(server.lastLogBody!['nozzleId'], '21');
      expect(session.logsFor('3'), hasLength(2));

      session.signOut();
      await tester.pumpWidget(const SizedBox());
      await tester.pump();
    });
  });

  group('Staff with the server', () {
    test('the CNIC and email typed on the form are sent, the CNIC in its usual form', () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'demo1234');

      await session.addStaff(
        name: ' Ali Raza ',
        role: 'Attendant',
        phone: '۰۳۰۳-4567890', // Urdu digits: sent as plain ones
        cnic: '3520276543219',
        email: ' ali@example.com ',
      );
      expect(server.lastStaffBody, {
        'name': 'Ali Raza',
        'role': 'Attendant',
        'phone': '0303-4567890',
        'cnic': '35202-7654321-9',
        'email': 'ali@example.com',
      });
      expect(session.staff.last.name, 'Ali Raza');

      // Left blank on the form: not sent at all.
      await session.addStaff(name: 'Bilal', role: 'Attendant', phone: '0300-1111111');
      expect(server.lastStaffBody!.keys, unorderedEquals(['name', 'role', 'phone']));
    });

    test('a CNIC already registered is refused with the server\'s message', () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'demo1234');
      final before = session.staff.length;
      await expectLater(
        session.addStaff(name: 'X', role: 'Attendant', phone: '0300-1111111', cnic: '35202 1111111 1'),
        throwsA(isA<ApiException>()
            .having((e) => e.message, 'message', 'A staff member with this CNIC is already registered.')),
      );
      expect(session.staff, hasLength(before));
    });
  });
}
