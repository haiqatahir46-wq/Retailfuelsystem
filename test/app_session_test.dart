import 'package:flutter_test/flutter_test.dart';
import 'package:petrolpump_flutter/data/demo_logs.dart';
import 'package:petrolpump_flutter/data/demo_owner.dart';
import 'package:petrolpump_flutter/data/demo_sales.dart';
import 'package:petrolpump_flutter/data/demo_tanks.dart';
import 'package:petrolpump_flutter/models/nozzle.dart';
import 'package:petrolpump_flutter/models/sales.dart';
import 'package:petrolpump_flutter/models/station.dart';
import 'package:petrolpump_flutter/models/tank_stock.dart';
import 'package:petrolpump_flutter/services/api_client.dart';
import 'package:petrolpump_flutter/state/app_session.dart';
import 'package:petrolpump_flutter/state/ids.dart';

/// Every id the demo data is keyed on. Nothing created in the app may reuse
/// one, or it would show that demo station's figures.
final _demoKeys = {...demoSalesByStation.keys, ...demoTankConfigs.keys};

AppSession _demoSession() => AppSession()..signInDemo(email: 'owner@example.com');

Future<AppSession> _signedUp({String name = 'Amir Filling', int count = 3}) async {
  final session = AppSession();
  await session.signUp(usernameOrEmail: 'amir@gmail.com', stationName: name, stationCount: count);
  return session;
}

void main() {
  test('starts signed out with nothing in it', () {
    final s = AppSession();
    expect(s.isSignedIn, isFalse);
    expect(s.owner, isNull);
    expect(s.stations, isEmpty);
    expect(s.currentStation, isNull);
  });

  group('signInDemo', () {
    test('gives the demo owner (with the typed email) and stations', () {
      final s = _demoSession();
      expect(s.isSignedIn, isTrue);
      expect(s.owner!.name, demoOwner.name);
      expect(s.owner!.email, 'owner@example.com');
      expect(s.stations.map((st) => st.id), ['station-1', 'station-2']);
      expect(s.currentStation!.id, 'station-1');
      expect(s.currentStation!.name, 'Amir Filling, Pattoki');
    });

    test('a blank email shows the demo one', () {
      final s = AppSession()..signInDemo(email: '  ');
      expect(s.owner!.email, demoOwner.email);
    });

    test('only a valid email becomes the owner\'s email; a username keeps the demo one', () {
      expect((AppSession()..signInDemo(email: ' amir@gmail.com ')).owner!.email, 'amir@gmail.com');
      for (final notEmail in ['amir', 'Amir Khan', 'amir@', '@gmail.com', 'amir@gmail', 'a b@c.d']) {
        final s = AppSession()..signInDemo(email: notEmail);
        expect(s.owner!.email, demoOwner.email, reason: notEmail);
        expect(s.owner!.name, demoOwner.name, reason: notEmail);
      }
    });

    test('the demo stations show the demo data', () {
      final s = _demoSession();
      expect(s.tanksFor('station-1').map((t) => t.id), tanksForStation('station-1').map((t) => t.id));
      expect(s.tanksFor('station-1').map((t) => t.currentVolume), tanksForStation('station-1').map((t) => t.currentVolume));
      expect(s.purchaseOrdersFor('station-2').map((o) => o.poNumber), purchaseOrdersFor('station-2').map((o) => o.poNumber));
      expect(s.logsFor('station-1'), logsFor('station-1'));
      expect(s.nozzlesFor('station-1'), hasLength(12));
    });

    test('demo nozzles are read afresh, not kept from sign-in', () {
      final s = _demoSession();
      final first = s.nozzlesFor('station-1');
      final again = s.nozzlesFor('station-1');
      expect(again.map((n) => n.id), first.map((n) => n.id));
      expect(identical(again.first, first.first), isFalse);
      // Pump 1 Nozzle 1 reported a minute before this read.
      final elapsed = DateTime.now().difference(again.firstWhere((n) => n.id == 'station-1-p1n1').lastUpdated);
      expect(elapsed, greaterThanOrEqualTo(const Duration(minutes: 1)));
      expect(elapsed, lessThan(const Duration(minutes: 2)));
    });

    test('lookups for a station the owner doesn\'t have are empty', () {
      final s = _demoSession();
      expect(s.tanksFor('no-such-station'), isEmpty);
      expect(s.purchaseOrdersFor('no-such-station'), isEmpty);
      expect(s.nozzlesFor('no-such-station'), isEmpty);
      expect(s.logsFor('no-such-station'), isEmpty);
    });

    test('an owner sign-in is not a station sign-in', () {
      expect(_demoSession().isStationSignIn, isFalse);
    });
  });

  group('signInStation (demo data)', () {
    test('holds the one station whose ID was typed, with no email', () async {
      final s = AppSession();
      await s.signInStation(stationId: ' 2 ', password: 'anything');
      expect(s.isSignedIn, isTrue);
      expect(s.isStationSignIn, isTrue);
      expect(s.stations.map((st) => st.id), ['station-2']);
      expect(s.currentStationId, 'station-2');
      expect(s.owner!.name, demoOwner.name);
      expect(s.owner!.email, isEmpty);
      expect(s.purchaseOrdersFor('station-2').map((o) => o.poNumber), purchaseOrdersFor('station-2').map((o) => o.poNumber));
      // The owner's other station is out of reach.
      expect(s.tanksFor('station-1'), isEmpty);
      expect(s.salesFor('station-1', SalesReportPeriod.today), isEmpty);
      s.selectStation('station-1');
      expect(s.currentStationId, 'station-2');
    });

    test('the full id and Urdu digits find the station too; an unknown one is the first', () {
      expect((AppSession()..signInStationDemo(stationId: 'station-2')).currentStationId, 'station-2');
      expect((AppSession()..signInStationDemo(stationId: '۲')).currentStationId, 'station-2');
      expect((AppSession()..signInStationDemo(stationId: '34')).currentStationId, 'station-1');
    });

    test('signing out, then in as the owner, ends the station sign-in', () {
      final s = AppSession()..signInStationDemo(stationId: '2');
      s.signOut();
      expect(s.isStationSignIn, isFalse);
      expect(s.isSignedIn, isFalse);
      s.signInDemo(email: 'owner@example.com');
      expect(s.isStationSignIn, isFalse);
      expect(s.stations, hasLength(2));
    });
  });

  group('signUp', () {
    test('the owner comes from what was typed', () async {
      expect((await _signedUp()).owner!.name, 'amir');
      expect((await _signedUp()).owner!.email, 'amir@gmail.com');
      final byName = AppSession();
      await byName.signUp(usernameOrEmail: 'Amir Khan', stationName: 'A', stationCount: 1);
      expect(byName.owner!.name, 'Amir Khan');
      expect(byName.owner!.email, '');
    });

    test('station ids are unique and never a demo key', () async {
      final ids = [...(await _signedUp(count: 20)).stations, ...(await _signedUp(count: 20)).stations]
          .map((st) => st.id)
          .toList();
      expect(ids, hasLength(40));
      expect(ids.toSet(), hasLength(40));
      expect(ids.where(_demoKeys.contains), isEmpty);
    });

    test('a signed-up station has no demo sales, tanks, orders, logs or nozzles', () async {
      final s = await _signedUp();
      expect(s.currentStation, s.stations.first);
      for (final st in s.stations) {
        for (final period in SalesReportPeriod.values) {
          expect(salesFor(st.id, period), isEmpty);
          expect(s.salesFor(st.id, period), isEmpty);
        }
        expect(s.tanksFor(st.id), isEmpty);
        expect(s.purchaseOrdersFor(st.id), isEmpty);
        expect(s.logsFor(st.id), isEmpty);
        expect(s.nozzlesFor(st.id), isEmpty);
      }
    });

    test('the demo stations are not the new owner\'s', () async {
      final s = await _signedUp();
      expect(s.stationById('station-1'), isNull);
      expect(s.tanksFor('station-1'), isEmpty);
      expect(s.purchaseOrdersFor('station-1'), isEmpty);
      expect(s.salesFor('station-1', SalesReportPeriod.today), isEmpty);
    });

    test('the station count is clamped', () async {
      expect((await _signedUp(count: 999999999)).stations, hasLength(Station.maxSignupStations));
      expect((await _signedUp(count: 0)).stations, hasLength(1));
      expect((await _signedUp(count: -4)).stations, hasLength(1));
    });

    test('a blank station name is normalised once, for every reader', () async {
      final s = await _signedUp(name: '   ', count: 2);
      expect(s.stations.first.name, 'Station 1');
      expect(s.currentStation!.name, 'Station 1');
      expect(s.stations[1].name, 'Station 2');
      expect((await _signedUp(name: '  Amir Filling ')).currentStation!.name, 'Amir Filling');
    });
  });

  group('stations', () {
    test('addStation builds tanks and nozzles from the form, with a fresh id', () async {
      final s = _demoSession();
      final added = (await s.addStation(
        name: '  New Station ',
        location: 'Lahore',
        nozzleCounts: const {'Petrol': 2, 'Diesel': 1},
        capacities: const {'Petrol': 20000, 'Diesel': 10000},
      ))!;
      expect(s.stations.last, added);
      expect(added.name, 'New Station');
      expect(_demoKeys.contains(added.id), isFalse);
      // Not made current: switching is Select Station's job.
      expect(s.currentStation!.id, 'station-1');

      final tanks = s.tanksFor(added.id);
      expect(tanks.map((t) => t.fuelName), ['Petrol', 'Diesel']);
      // No sales yet, so every tank is full and healthy.
      expect(tanks.map((t) => t.currentVolume), [20000, 10000]);
      expect(tanks.first.threshold, 20000 * Station.defaultThresholdFraction);
      expect(tanks.every((t) => t.health == TankHealth.healthy), isTrue);

      final nozzles = s.nozzlesFor(added.id);
      expect(nozzles, hasLength(3));
      expect(nozzles.every((n) => n.status == NozzleStatus.idle && n.litres == 0), isTrue);
      expect(s.logsFor(added.id), isEmpty);
      expect(s.purchaseOrdersFor(added.id), isEmpty);
    });

    test('a blank added station name becomes "Station N"', () async {
      final s = _demoSession();
      final added = (await s.addStation(name: ' ', location: '', nozzleCounts: const {}, capacities: const {}))!;
      expect(added.name, 'Station 3');
    });

    test('two added stations get different ids', () async {
      final s = _demoSession();
      final a = (await s.addStation(name: 'A', location: '', nozzleCounts: const {}, capacities: const {}))!;
      final b = (await s.addStation(name: 'B', location: '', nozzleCounts: const {}, capacities: const {}))!;
      expect(a.id, isNot(b.id));
    });

    test('selectStation switches the current station; an unknown id is ignored', () {
      final s = _demoSession();
      s.selectStation('station-2');
      expect(s.currentStation!.id, 'station-2');
      s.selectStation('no-such-station');
      expect(s.currentStation!.id, 'station-2');
    });

    test('updateStationLocation changes only the location', () async {
      final s = _demoSession();
      await s.updateStationLocation('station-1', '  Main Bazaar, Pattoki  ');
      final st = s.stationById('station-1')!;
      expect(st.location, 'Main Bazaar, Pattoki');
      expect(st.name, 'Amir Filling, Pattoki');
    });
  });

  group('suspending a station', () {
    test('a suspended station stays listed with its data, and can be made active again', () async {
      final s = _demoSession();
      final orders = s.purchaseOrdersFor('station-2').length;
      await s.setStationSuspended('station-2', suspended: true);
      expect(s.stationById('station-2')!.status, StationStatus.suspended);
      expect(s.stations, hasLength(2));
      expect(s.purchaseOrdersFor('station-2'), hasLength(orders)); // its history stays
      expect(s.currentStationId, 'station-1');

      await s.setStationSuspended('station-2', suspended: false);
      expect(s.stationById('station-2')!.status, StationStatus.active);
    });

    test("a suspended station can't be selected", () async {
      final s = _demoSession();
      await s.setStationSuspended('station-2', suspended: true);
      s.selectStation('station-2');
      expect(s.currentStationId, 'station-1');
    });

    test('suspending the current station switches to one that is not suspended', () async {
      final s = _demoSession();
      await s.setStationSuspended('station-1', suspended: true);
      expect(s.currentStationId, 'station-2');
    });

    test("the last station that isn't suspended is refused, and says why", () async {
      final s = _demoSession();
      await s.setStationSuspended('station-2', suspended: true);
      const message = "You can't suspend all your stations. Keep at least one active.";
      expect(s.suspendRefusal('station-1'), message);
      await expectLater(
        s.setStationSuspended('station-1', suspended: true),
        throwsA(isA<ApiException>().having((e) => e.message, 'message', message)),
      );
      expect(s.stationById('station-1')!.isSuspended, isFalse);
      expect(s.suspendRefusal('station-2'), isNull); // already suspended: nothing to refuse
    });

    test("a station still being set up can't be suspended", () async {
      final s = await _signedUp(count: 2); // the second is pending
      final pending = s.stations[1];
      expect(pending.status, StationStatus.pending);
      expect(s.suspendRefusal(pending.id), "This station isn't set up yet, so it can't be suspended or made active.");
      await expectLater(s.setStationSuspended(pending.id, suspended: true), throwsA(isA<ApiException>()));
      expect(s.stationById(pending.id)!.status, StationStatus.pending);
    });

    test('an unknown station, or one already in that state, changes nothing', () async {
      final s = _demoSession();
      var notified = 0;
      s.addListener(() => notified++);
      await s.setStationSuspended('no-such-station', suspended: true);
      await s.setStationSuspended('station-2', suspended: false); // already active
      expect(notified, 0);
    });
  });

  group('setThreshold', () {
    test('changes that tank\'s threshold and health, and only that tank\'s', () async {
      final s = _demoSession();
      TankStock petrol() => s.tanksFor('station-1').firstWhere((t) => t.id == 'station-1-petrol');
      // 7,000 L left against the demo 18,000 L threshold.
      expect(petrol().health, TankHealth.critical);

      expect(await s.setThreshold('station-1-petrol', 5000), isTrue);
      expect(petrol().threshold, 5000);
      expect(petrol().health, TankHealth.healthy);
      expect(s.tanksFor('station-1').firstWhere((t) => t.id == 'station-1-diesel').threshold, 18000);
    });

    test('rejects a value that isn\'t a finite, non-negative number of litres', () async {
      final s = _demoSession();
      expect(await s.setThreshold('station-1-petrol', -1), isFalse);
      expect(await s.setThreshold('station-1-petrol', double.nan), isFalse);
      expect(await s.setThreshold('station-1-petrol', double.infinity), isFalse);
      expect(s.tanksFor('station-1').first.threshold, 18000);
    });
  });

  group('placeReorder', () {
    /// One of [s]'s tanks by id, e.g. 'station-1-diesel', with today's level.
    TankStock tankOf(AppSession s, String stationId, String tankId) =>
        s.tanksFor(stationId).firstWhere((t) => t.id == tankId);

    test('adds a pending order dated today at the top, with a unique PO number', () async {
      final s = _demoSession();
      // Diesel: 16,000 L of 25,000, nothing on order, so 9,000 L of room.
      final tank = tankOf(s, 'station-1', 'station-1-diesel');
      // Captured first: the order is dated by the clock inside placeReorder,
      // which is already the next day if this runs across midnight.
      final before = DateTime.now();
      final first = (await s.placeReorder(stationId: 'station-1', tank: tank, litres: 5000))!;
      final second = (await s.placeReorder(stationId: 'station-1', tank: tank, litres: 3000))!;

      final orders = s.purchaseOrdersFor('station-1');
      expect(orders.first, second);
      expect(orders[1], first);
      expect(orders, hasLength(purchaseOrdersFor('station-1').length + 2));
      expect(second.status, PurchaseOrderStatus.pending);
      expect(second.tankId, tank.id);
      expect(second.fuelName, tank.fuelName);
      expect(second.litres, 3000);
      final today = DateTime(before.year, before.month, before.day);
      expect(second.date, anyOf(today, DateTime(before.year, before.month, before.day + 1)));

      final numbers = orders.map((o) => o.poNumber).toList();
      expect(numbers.toSet(), hasLength(numbers.length));
      // Placed at station-1 only.
      expect(s.purchaseOrdersFor('station-2'), hasLength(purchaseOrdersFor('station-2').length));
    });

    test('PO numbers carry on after the highest one the owner has, at any station', () async {
      final s = _demoSession();
      final year = DateTime.now().year;
      // The demo orders go up to PO-2026-0063 (at station-1).
      final a = (await s.placeReorder(stationId: 'station-2', tank: tankOf(s, 'station-2', 'station-2-diesel'), litres: 100))!;
      final b = (await s.placeReorder(stationId: 'station-1', tank: tankOf(s, 'station-1', 'station-1-diesel'), litres: 100))!;
      expect(a.poNumber, 'PO-$year-0064');
      expect(b.poNumber, 'PO-$year-0065');
    });

    test('pendingLitresFor adds up the pending demo and session orders for one tank', () async {
      final s = _demoSession();
      // The demo PO-2026-0063: 15,000 L of Petrol on its way to station-1.
      expect(s.pendingLitresFor('station-1-petrol'), 15000);
      expect(s.pendingLitresFor('station-1-diesel'), 0); // only a delivered order
      expect(s.pendingLitresFor('station-2-petrol'), 8000);
      expect(s.pendingLitresFor('no-such-tank'), 0);

      await s.placeReorder(stationId: 'station-1', tank: tankOf(s, 'station-1', 'station-1-diesel'), litres: 2500);
      expect(s.pendingLitresFor('station-1-diesel'), 2500);
      expect(s.pendingLitresFor('station-2-diesel'), 0);

      // A new owner never counts the demo orders.
      expect((await _signedUp()).pendingLitresFor('station-1-petrol'), 0);
    });

    test('rejects an order bigger than the tank\'s room, counting what is already on order', () async {
      final s = _demoSession();
      // Diesel: 9,000 L of space, nothing on order.
      final diesel = tankOf(s, 'station-1', 'station-1-diesel');
      expect(await s.placeReorder(stationId: 'station-1', tank: diesel, litres: 9001), isNull);
      expect(await s.placeReorder(stationId: 'station-1', tank: diesel, litres: 9000), isNotNull);
      // Now fully on order: the same 9,000 L of space can't be ordered twice.
      expect(await s.placeReorder(stationId: 'station-1', tank: diesel, litres: 1), isNull);

      // Petrol: 18,000 L of space, 15,000 already on order, so 3,000 L of room.
      final petrol = tankOf(s, 'station-1', 'station-1-petrol');
      expect(await s.placeReorder(stationId: 'station-1', tank: petrol, litres: 3001), isNull);
      expect(await s.placeReorder(stationId: 'station-1', tank: petrol, litres: 3000), isNotNull);
      expect(s.pendingLitresFor('station-1-petrol'), 18000);

      // Exactly the two orders that fitted were placed.
      expect(s.purchaseOrdersFor('station-1'), hasLength(purchaseOrdersFor('station-1').length + 2));
    });

    test('rejects a full tank, and a tank that isn\'t that station\'s', () async {
      final s = _demoSession();
      final added =
          (await s.addStation(name: 'New', location: '', nozzleCounts: const {}, capacities: const {'Petrol': 20000}))!;
      // No sales yet, so its tank is full.
      expect(await s.placeReorder(stationId: added.id, tank: s.tanksFor(added.id).single, litres: 1), isNull);
      expect(await s.placeReorder(stationId: 'station-1', tank: tankOf(s, 'station-2', 'station-2-diesel'), litres: 100),
          isNull);
      expect(s.purchaseOrdersFor('station-1'), hasLength(purchaseOrdersFor('station-1').length));
      expect(s.purchaseOrdersFor(added.id), isEmpty);
    });

    test('places nothing for zero, negative or non-finite litres, or another owner\'s station', () async {
      final s = _demoSession();
      final tank = s.tanksFor('station-1').first;
      expect(await s.placeReorder(stationId: 'station-1', tank: tank, litres: 0), isNull);
      expect(await s.placeReorder(stationId: 'station-1', tank: tank, litres: -10), isNull);
      expect(await s.placeReorder(stationId: 'station-1', tank: tank, litres: double.nan), isNull);
      expect(await s.placeReorder(stationId: 'no-such-station', tank: tank, litres: 100), isNull);
      expect(s.purchaseOrdersFor('station-1'), hasLength(purchaseOrdersFor('station-1').length));
    });
  });

  test('signOut clears everything', () async {
    final s = _demoSession();
    await s.setThreshold('station-1-petrol', 5000);
    await s.placeReorder(stationId: 'station-1', tank: s.tanksFor('station-1').first, litres: 100);
    expect(s.purchaseOrdersFor('station-1'), hasLength(purchaseOrdersFor('station-1').length + 1));
    s.signOut();
    expect(s.isSignedIn, isFalse);
    expect(s.owner, isNull);
    expect(s.stations, isEmpty);
    expect(s.currentStation, isNull);
    expect(s.tanksFor('station-1'), isEmpty);

    // A fresh sign-in starts clean: no threshold or order carried over.
    s.signInDemo(email: 'x@example.com');
    expect(s.tanksFor('station-1').first.threshold, 18000);
    expect(s.purchaseOrdersFor('station-1'), hasLength(purchaseOrdersFor('station-1').length));
  });

  test('every change notifies listeners', () async {
    final s = AppSession();
    var calls = 0;
    s.addListener(() => calls++);
    s.signInDemo(email: 'a@b.c');
    s.selectStation('station-2');
    await s.addStation(name: 'N', location: '', nozzleCounts: const {}, capacities: const {});
    await s.updateStationLocation('station-2', 'Somewhere');
    await s.setThreshold('station-2-petrol', 100);
    await s.placeReorder(stationId: 'station-2', tank: s.tanksFor('station-2').first, litres: 100);
    s.signOut();
    expect(calls, 7);
  });

  test('demo mode: no server, so signIn is the demo account and data needs no loading', () async {
    final s = AppSession();
    expect(s.usesServer, isFalse);
    await s.signIn(email: 'amir@gmail.com', password: 'anything');
    expect(s.owner!.email, 'amir@gmail.com');
    expect(s.hasDataFor('station-1'), isTrue);
    expect(s.salesFor('station-1', SalesReportPeriod.today), salesFor('station-1', SalesReportPeriod.today));
    expect(s.salesFor('no-such-station', SalesReportPeriod.today), isEmpty);
  });

  group('ids', () {
    test('newId never repeats, even for many calls in a tight loop', () {
      final ids = [for (var i = 0; i < 10000; i++) newId('x')];
      expect(ids.toSet(), hasLength(ids.length));
      expect(ids.every((id) => id.startsWith('x-') && id.split('-').length == 3), isTrue);
    });

    test('nextPoNumber continues after the highest sequence, whatever its year', () {
      final now = DateTime(2027, 3, 1);
      expect(nextPoNumber(['PO-2026-0063', 'PO-2026-0058'], now), 'PO-2027-0064');
      expect(nextPoNumber(['PO-2025-0100', 'PO-2026-0007'], now), 'PO-2027-0101');
      expect(nextPoNumber(['PO-2026-9999'], now), 'PO-2027-10000');
    });

    test('nextPoNumber skips numbers in another form and starts at 0001', () {
      final now = DateTime(2026, 10, 13);
      expect(nextPoNumber(const [], now), 'PO-2026-0001');
      expect(nextPoNumber(['PO-MG7K2Q1X-3', 'garbage', 'PO-26-0500', 'PO-2026-0002'], now), 'PO-2026-0003');
      expect(nextPoNumber(['PO-2026-99999999999999999999999'], now), 'PO-2026-0001');
    });

    test('nextPoNumber never gives an existing number', () {
      final now = DateTime(2026, 10, 13);
      final numbers = <String>['PO-2026-0063'];
      for (var i = 0; i < 50; i++) {
        final next = nextPoNumber(numbers, now);
        expect(numbers, isNot(contains(next)));
        numbers.add(next);
      }
    });
  });
}
