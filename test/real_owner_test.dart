import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:petrolpump_flutter/main.dart';
import 'package:petrolpump_flutter/models/owner.dart';
import 'package:petrolpump_flutter/models/sales.dart';
import 'package:petrolpump_flutter/navigation/login_flow.dart';
import 'package:petrolpump_flutter/navigation/main_tabs_flow.dart';
import 'package:petrolpump_flutter/navigation/profile_flow.dart';
import 'package:petrolpump_flutter/screens/login_screen.dart';
import 'package:petrolpump_flutter/screens/settings_screen.dart';
import 'package:petrolpump_flutter/state/app_session.dart';
import 'package:petrolpump_flutter/widgets/app_text_field.dart';

import 'support/fake_api_server.dart';

/// The app made real for owners: the account's real age on Profile,
/// Remember me that keeps the sign-in, buttons with nothing behind them
/// hidden, and revenue as the server recorded it.

void _useTallSurface(WidgetTester tester) {
  tester.view.physicalSize = const Size(1200, 2400);
  tester.view.devicePixelRatio = 2;
  addTearDown(tester.view.reset);
}

Finder _field(String label) =>
    find.descendant(of: find.widgetWithText(AppTextField, label), matching: find.byType(EditableText));

AppSession _session(FakeApiServer server, MemorySessionStore kept) =>
    AppSession(api: server.api(), addressStore: MemoryAddressStore(), sessionStore: kept);

Future<void> _end(WidgetTester tester, AppSession session) async {
  session.signOut();
  await tester.pumpWidget(const SizedBox());
  await tester.pump();
}

void main() {
  group("Profile: the account's real age", () {
    test('accountAge counts whole years, then months, then days', () {
      final made = DateTime(2026, 10, 27);
      expect(accountAge(made, DateTime(2026, 10, 27, 23, 59)), (value: 0, unit: 'Days'));
      expect(accountAge(made, DateTime(2026, 10, 28)), (value: 1, unit: 'Day'));
      expect(accountAge(made, DateTime(2026, 11, 26)), (value: 30, unit: 'Days'));
      expect(accountAge(made, DateTime(2026, 11, 27)), (value: 1, unit: 'Month'));
      expect(accountAge(made, DateTime(2027, 3, 1)), (value: 4, unit: 'Months'));
      expect(accountAge(made, DateTime(2027, 10, 26)), (value: 11, unit: 'Months'));
      expect(accountAge(made, DateTime(2027, 10, 27)), (value: 1, unit: 'Year'));
      expect(accountAge(made, DateTime(2029, 12, 1)), (value: 3, unit: 'Years'));
      expect(accountAge(made, DateTime(2026, 10, 1)), (value: 0, unit: 'Days')); // a clock that's behind
    });

    test('the server sends the day the account was made', () async {
      final server = FakeApiServer()..since = '2025-06-15';
      final api = server.api();
      final owner = await api.login(email: 'owner@parco.example', password: 'demo1234');
      expect(owner!.since, DateTime(2025, 6, 15));
    });

    testWidgets("Profile shows it, and leaves out Edit Profile and Account Details", (tester) async {
      _useTallSurface(tester);
      final server = FakeApiServer();
      final session = _session(server, MemorySessionStore());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'demo1234');
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: ProfileFlow(navIndex: 0))));
      await tester.pumpAndSettle();

      final age = accountAge(DateTime(2026, 10, 27), DateTime.now());
      expect(find.text('${age.value}'), findsWidgets);
      expect(find.text(age.unit), findsOneWidget);
      expect(find.text('Years'), age.unit == 'Years' ? findsOneWidget : findsNothing); // no made-up "3 Years"
      expect(find.text('Edit Profile'), findsNothing);
      expect(find.text('Account Details'), findsNothing);
      expect(find.text('Help & Support'), findsOneWidget);
      await _end(tester, session);
    });

    testWidgets('on the demo data, with no such day, the figure is left out', (tester) async {
      _useTallSurface(tester);
      final demo = AppSession()..signInDemo(email: 'owner@example.com');
      addTearDown(demo.dispose);
      await tester.pumpWidget(AppSessionScope(session: demo, child: const MaterialApp(home: ProfileFlow(navIndex: 0))));
      await tester.pumpAndSettle();
      expect(find.text('Nozzles'), findsWidgets); // the stat, and the bottom bar
      for (final unit in ['Years', 'Year', 'Months', 'Month', 'Days', 'Day']) {
        expect(find.text(unit), findsNothing, reason: unit);
      }
    });
  });

  group('Nothing that does nothing', () {
    testWidgets('Login shows no "Forgot Password?", and no Remember me without a server', (tester) async {
      _useTallSurface(tester);
      final demo = AppSession();
      addTearDown(demo.dispose);
      await tester.pumpWidget(AppSessionScope(session: demo, child: const MaterialApp(home: LoginFlow())));
      await tester.pumpAndSettle();
      expect(find.text('Forgot Password?'), findsNothing);
      expect(find.text('Remember me'), findsNothing);
      expect(find.text('Sign In'), findsWidgets);
    });

    testWidgets('Settings has no switches that change nothing', (tester) async {
      await tester.pumpWidget(const MaterialApp(home: SettingsScreen()));
      expect(find.byType(Switch), findsNothing);
      expect(find.text('Low-stock alerts'), findsNothing);
      expect(find.text('App version'), findsOneWidget);
      expect(find.text('Log Out'), findsOneWidget);
    });
  });

  group('Revenue as the server recorded it', () {
    test("each row's revenue comes from the server, and a period adds it up", () async {
      final server = FakeApiServer()..recordedRevenue = true;
      final session = _session(server, MemorySessionStore());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'demo1234');

      final today = PeriodSales.sum(session.salesFor('3', SalesReportPeriod.today));
      expect(today.petrolRevenue, 52000); // 1,000 L at the Rs 52 charged, not the app's Rs 50
      expect(today.revenueOf('Diesel'), 23500);
      expect(today.revenueOf('Hi-Octane'), 6100);
      expect(today.totalRevenue, 81600);
      final week = PeriodSales.sum(session.salesFor('3', SalesReportPeriod.weekly));
      expect(week.petrolRevenue, 52 * 1000.0 * (1 + 2 + 3 + 4 + 5 + 6 + 7));
    });

    test('without it (the demo data), revenue is litres x the price, as before', () {
      const row = PeriodSales(label: 'Today', petrolL: 10, dieselL: 10, octaneL: 10);
      expect(row.totalRevenue, 10 * 50 + 10 * 48 + 10 * 60);
      expect(row.revenueOf('Petrol'), 500);
      expect(PeriodSales.sum([row, row]).totalRevenue, 2 * (500 + 480 + 600));
    });

    testWidgets("the Dashboard shows the server's figure", (tester) async {
      _useTallSurface(tester);
      final server = FakeApiServer()..recordedRevenue = true;
      final session = _session(server, MemorySessionStore());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'demo1234');
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: MainTabsFlow())));
      await tester.pumpAndSettle();
      expect(find.text('81,600'), findsWidgets); // Revenue Today, from the server
      expect(find.text('79,800'), findsNothing); // what the app's fixed prices would have said
      await _end(tester, session);
    });
  });

  group('Remember me', () {
    test('ticked, the sign-in is kept; the next start goes straight to the stations', () async {
      final server = FakeApiServer();
      final kept = MemorySessionStore();
      final first = _session(server, kept)..keepSignedIn = true;
      addTearDown(first.dispose);
      await first.signIn(email: 'owner@parco.example', password: 'demo1234');
      expect(kept.kept, (token: 'secret-token', server: 'http://api.test'));

      // The app starts again: a new session, the same device.
      final next = _session(server, kept);
      addTearDown(next.dispose);
      expect(await next.resumeSavedSession(), isTrue);
      expect(next.isSignedIn, isTrue);
      expect(next.owner!.name, 'Demo Owner');
      expect(next.isStationSignIn, isFalse);
      expect(next.staff, hasLength(2));
      expect(next.hasDataFor('3'), isTrue);
      expect(next.keepSignedIn, isTrue);
      expect(server.requests.where((r) => r == 'POST /auth/login'), hasLength(1)); // no password the second time
    });

    test('not ticked, nothing is kept (and an old kept one is forgotten)', () async {
      final server = FakeApiServer();
      final kept = MemorySessionStore((token: 'old-token', server: 'http://api.test'));
      final session = _session(server, kept);
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'demo1234');
      expect(kept.kept, isNull);
      expect(await _session(server, kept).resumeSavedSession(), isFalse);
    });

    test('a station sign-in is kept as a station sign-in', () async {
      final server = FakeApiServer();
      final kept = MemorySessionStore();
      final first = _session(server, kept)..keepSignedIn = true;
      addTearDown(first.dispose);
      await first.signInStation(stationId: '3', password: 'Station-Pass-3');

      final next = _session(server, kept);
      addTearDown(next.dispose);
      expect(await next.resumeSavedSession(), isTrue);
      expect(next.isStationSignIn, isTrue);
      expect(next.stations.map((s) => s.id), ['3']);
      expect(next.staff, isEmpty);
    });

    test('with two-step login, the code is asked once, then the sign-in is kept', () async {
      final server = FakeApiServer()..twoStep = true;
      final kept = MemorySessionStore();
      final first = _session(server, kept)..keepSignedIn = true;
      addTearDown(first.dispose);
      await first.signIn(email: 'owner@parco.example', password: 'demo1234');
      expect(kept.kept, isNull); // the password alone isn't a sign-in
      await first.signInWithCode(FakeApiServer.code);
      expect(kept.kept?.token, 'secret-token');
    });

    test('a session the server has ended is forgotten', () async {
      final server = FakeApiServer();
      final kept = MemorySessionStore((token: 'ended-token', server: 'http://api.test'));
      final session = _session(server, kept);
      addTearDown(session.dispose);
      expect(await session.resumeSavedSession(), isFalse);
      expect(session.isSignedIn, isFalse);
      expect(kept.kept, isNull);
    });

    test("one kept for another server isn't used", () async {
      final server = FakeApiServer();
      final kept = MemorySessionStore((token: 'secret-token', server: 'https://other.trycloudflare.com'));
      final session = _session(server, kept);
      addTearDown(session.dispose);
      server.token = 'secret-token';
      expect(await session.resumeSavedSession(), isFalse);
      expect(server.requests, isEmpty); // never even sent to this server
      expect(kept.kept, isNull);
    });

    test('Log Out forgets it', () async {
      final server = FakeApiServer();
      final kept = MemorySessionStore();
      final session = _session(server, kept)..keepSignedIn = true;
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'demo1234');
      expect(kept.kept, isNotNull);
      session.signOut();
      await Future<void>.delayed(Duration.zero);
      expect(kept.kept, isNull);
    });

    testWidgets("Login's tick sets it, and it shows only with a server", (tester) async {
      _useTallSurface(tester);
      final server = FakeApiServer();
      final kept = MemorySessionStore();
      final session = _session(server, kept);
      addTearDown(session.dispose);
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: LoginFlow())));
      await tester.pumpAndSettle();

      expect(find.text('Remember me'), findsOneWidget);
      final tick = find.ancestor(of: find.text('Remember me'), matching: find.byType(InkWell)).first;
      expect(tester.getSize(tick).height, greaterThanOrEqualTo(48));
      await tester.tap(find.text('Remember me'));
      await tester.pump();
      expect(session.keepSignedIn, isTrue);
      expect(tester.widget<Checkbox>(find.byType(Checkbox)).value, isTrue);

      await tester.enterText(_field('Email / Username'), 'owner@parco.example');
      await tester.enterText(_field('Password'), 'demo1234');
      await tester.tap(find.widgetWithText(ElevatedButton, 'Sign In'));
      await tester.pumpAndSettle();
      expect(find.byType(MainTabsFlow), findsOneWidget);
      expect(kept.kept?.token, 'secret-token');
      await _end(tester, session);
    });

    testWidgets('the app opens on the stations when a kept sign-in still works', (tester) async {
      _useTallSurface(tester);
      final server = FakeApiServer()..token = 'secret-token';
      final kept = MemorySessionStore((token: 'secret-token', server: 'http://api.test'));
      final session = _session(server, kept);
      addTearDown(session.dispose);
      await session.startUp();
      await tester.pumpWidget(MyApp(session: session));
      await tester.pump(const Duration(seconds: 4)); // past the splash
      await tester.pumpAndSettle();
      expect(find.byType(MainTabsFlow), findsOneWidget);
      expect(find.byType(LoginScreen), findsNothing);
      await _end(tester, session);
    });
  });
}
