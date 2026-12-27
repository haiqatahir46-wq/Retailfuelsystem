import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:petrolpump_flutter/models/forecast.dart';
import 'package:petrolpump_flutter/navigation/main_tabs_flow.dart';
import 'package:petrolpump_flutter/state/app_session.dart';
import 'package:petrolpump_flutter/widgets/forecast_card.dart';

import 'support/fake_api_server.dart';

/// The Dashboard's sales forecast: the server's neural network
/// (backend/app/forecast.py), as the app reads, keeps and shows it.

final _days = [for (var i = 0; i < 7; i++) DateTime(2026, 12, 27 + i)];

TankOutlook _tank({bool already = false, DateTime? on, bool known = true, String fuel = 'Petrol', String id = '7'}) =>
    TankOutlook(
      tankId: id,
      fuelName: fuel,
      currentVolume: 20000,
      threshold: 18000,
      alreadyBelow: already,
      belowOn: on,
      known: known,
    );

/// Three grades and four tanks: everything the card can show at once.
SalesForecast _full() => SalesForecast(
      days: _days,
      model: ForecastModelInfo(
        trainedFor: DateTime(2026, 12, 27),
        hiddenNeurons: 16,
        parameters: 695,
        trainSamples: 1644,
        testSamples: 132,
        epochs: 402,
        testError: const ForecastErrors(network: 0.0356, lastWeek: 0.0492, average: 0.0626),
      ),
      grades: const [
        GradeForecast(fuelName: 'Petrol', litres: [17000, 17500.5, 18000, 17200, 19500, 16800, 17969]),
        GradeForecast(fuelName: 'Diesel', litres: [8800, 8700, 8900, 9000, 9700, 8500, 8311.5]),
        GradeForecast(fuelName: 'Hi-Octane', reason: 'Needs 28 days of sales history; has 12.'),
      ],
      tanks: [
        _tank(already: true),
        _tank(fuel: 'Diesel', id: '8', on: DateTime(2026, 12, 29)),
        _tank(fuel: 'Diesel', id: '9'),
        _tank(fuel: 'Hi-Octane', id: '10', known: false),
      ],
    );

Future<void> _pumpCard(WidgetTester tester, SalesForecast forecast, {double width = 1200, double textScale = 1}) async {
  tester.view.physicalSize = Size(width, 2400);
  tester.view.devicePixelRatio = 1;
  tester.platformDispatcher.textScaleFactorTestValue = textScale;
  addTearDown(tester.view.reset);
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  await tester.pumpWidget(MaterialApp(
    home: Scaffold(
      body: SingleChildScrollView(
        child: Padding(padding: const EdgeInsets.all(20), child: ForecastCard(forecast: forecast)),
      ),
    ),
  ));
}

void main() {
  group('the forecast in words', () {
    test('percentages, totals and the network against the simple rules', () {
      expect(formatShare(0.0356), '3.6%');
      expect(formatShare(1.4831), '148.3%');
      expect(const GradeForecast(fuelName: 'Petrol', litres: [1, 2.5, 3]).total, 6.5);
      expect(const GradeForecast(fuelName: 'Petrol').total, isNull);
      expect(const ForecastErrors(network: 0.036, lastWeek: 0.049, average: 0.063).networkIsBest, isTrue);
      expect(const ForecastErrors(network: 1.48, lastWeek: 0.92, average: 1.54).networkIsBest, isFalse);
    });

    test('each tank: now, today, tomorrow, a later day, never, or unknown', () {
      expect(tankOutlookText(_tank(already: true), 'Petrol tank', _days), 'Petrol tank: below its threshold now');
      expect(tankOutlookText(_tank(on: _days[0]), 'Petrol tank', _days),
          'Petrol tank: below its threshold today, if no fuel comes');
      expect(tankOutlookText(_tank(on: _days[1]), 'Petrol tank', _days),
          'Petrol tank: below its threshold tomorrow, if no fuel comes');
      expect(tankOutlookText(_tank(on: DateTime(2026, 12, 29)), 'Diesel tank 1', _days),
          'Diesel tank 1: below its threshold on Tue 29 Dec 2026, if no fuel comes');
      expect(tankOutlookText(_tank(), 'Petrol tank', _days), 'Petrol tank: stays above its threshold all 7 days');
      expect(tankOutlookText(_tank(known: false), 'Petrol tank', _days), 'Petrol tank: no forecast for Petrol yet');
    });

    test("the model's line: its error next to the two rules, or why it isn't checked yet", () {
      final checked = modelSummary(_full().model);
      expect(checked, contains('695 weights, trained 27 Dec 2026'));
      expect(checked, contains('off by 3.6%: better than both simple rules'));
      expect(checked, contains('same day last week 4.9%, 28-day average 6.3%'));
      final worse = modelSummary(ForecastModelInfo(
        trainedFor: DateTime(2026, 12, 27),
        hiddenNeurons: 16,
        parameters: 695,
        trainSamples: 10,
        testSamples: 10,
        epochs: 5,
        testError: const ForecastErrors(network: 1.48, lastWeek: 0.92, average: 1.54),
      ));
      expect(worse, contains('not better than both simple rules yet'));
      expect(modelSummary(null), contains('checked once a station has 91 days of sales'));
    });
  });

  group('ForecastCard', () {
    testWidgets('shows each grade, each tank and how good the network is', (tester) async {
      await _pumpCard(tester, _full());
      expect(find.text('Next 7 Days (AI Forecast)'), findsOneWidget);
      expect(find.text('123,970 L'), findsOneWidget); // Petrol's 7 days
      expect(find.text('About 17,710 L a day'), findsOneWidget);
      expect(find.text('61,912 L'), findsOneWidget); // Diesel's
      expect(find.text('Needs 28 days of sales history; has 12.'), findsOneWidget); // Hi-Octane: no forecast yet
      expect(find.text('Petrol tank: below its threshold now'), findsOneWidget);
      // Two Diesel tanks are told apart.
      expect(find.text('Diesel tank 1: below its threshold on Tue 29 Dec 2026, if no fuel comes'), findsOneWidget);
      expect(find.text('Diesel tank 2: stays above its threshold all 7 days'), findsOneWidget);
      expect(find.text('Hi-Octane tank: no forecast for Hi-Octane yet'), findsOneWidget);
      expect(find.textContaining('better than both simple rules'), findsOneWidget);
    });

    testWidgets('no forecast yet: says why, and nothing else', (tester) async {
      await _pumpCard(tester, const SalesForecast.unavailable('Needs 28 days of sales history; has 12.'));
      expect(find.text('Needs 28 days of sales history; has 12.'), findsOneWidget);
      expect(find.textContaining('L a day'), findsNothing);
      expect(find.textContaining('tank'), findsNothing);
    });

    testWidgets('fits a 320dp phone at 130% and 135% text', (tester) async {
      for (final scale in [1.3, 1.35]) {
        await _pumpCard(tester, _full(), width: 320, textScale: scale);
        expect(tester.takeException(), isNull, reason: '$scale');
      }
    });

    testWidgets('its title is a heading for screen readers', (tester) async {
      final handle = tester.ensureSemantics();
      await _pumpCard(tester, _full());
      expect(
        tester.getSemantics(find.text('Next 7 Days (AI Forecast)')),
        matchesSemantics(label: 'Next 7 Days (AI Forecast)', isHeader: true),
      );
      handle.dispose();
    });
  });

  group('with the server', () {
    test('ApiClient reads the forecast, and the answer for too little history', () async {
      final server = FakeApiServer();
      final api = server.api();
      await api.login(email: 'owner@parco.example', password: 'test-password');
      final forecast = await api.forecast('3');
      expect(forecast.available, isTrue);
      expect(forecast.days, hasLength(7));
      expect(forecast.days.first, DateTime(2026, 12, 27));
      expect(forecast.model!.parameters, 695);
      expect(forecast.model!.testError!.network, 0.0356);
      expect(forecast.grades.map((g) => g.fuelName), ['Petrol', 'Diesel']);
      expect(forecast.grades.first.total, 123969.5);
      expect(forecast.grades.last.ready, isFalse);
      expect(forecast.grades.last.reason, 'Needs 28 days of sales history; has 12.');
      expect(forecast.tanks.single.alreadyBelow, isTrue);
      expect(forecast.tanks.single.belowOn, DateTime(2026, 12, 27));

      server.forecastReady = false;
      final none = await api.forecast('3');
      expect(none.available, isFalse);
      expect(none.reason, 'Needs 28 days of sales history; has 12.');
    });

    test('the session loads it after the station, keeps it, and forgets it on sign-out', () async {
      final server = FakeApiServer();
      final session = AppSession(api: server.api(), addressStore: MemoryAddressStore(), sessionStore: MemorySessionStore());
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      await pumpEventQueue();
      expect(server.requests, contains('GET /stations/3/forecast'));
      expect(session.forecastFor('3')!.grades.first.total, 123969.5);
      expect(session.forecastFor('999'), isNull); // not the owner's
      session.signOut();
      expect(session.forecastFor('3'), isNull);
      session.dispose();
    });

    test("a forecast that fails doesn't stop the station loading, and shows nothing", () async {
      final server = FakeApiServer()..failForecast = true;
      final session = AppSession(api: server.api(), addressStore: MemoryAddressStore(), sessionStore: MemorySessionStore());
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      await pumpEventQueue();
      expect(session.hasDataFor('3'), isTrue);
      expect(session.loadErrorFor('3'), isNull);
      expect(session.forecastFor('3'), isNull);
      session.signOut();
      session.dispose();
    });

    test('on demo data there is no forecast (the server makes it)', () {
      final demo = AppSession()..signInDemo(email: 'owner@example.com');
      expect(demo.forecastFor(demo.currentStationId!), isNull);
      demo.dispose();
    });

    testWidgets("the Dashboard shows it under the sales trend, above the fuel breakdown", (tester) async {
      tester.view.physicalSize = const Size(1200, 4000);
      tester.view.devicePixelRatio = 2;
      addTearDown(tester.view.reset);
      final server = FakeApiServer();
      final session = AppSession(api: server.api(), addressStore: MemoryAddressStore(), sessionStore: MemorySessionStore());
      addTearDown(session.dispose);
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: MainTabsFlow())));
      await tester.pumpAndSettle();

      expect(find.byType(ForecastCard), findsOneWidget);
      expect(find.text('123,970 L'), findsOneWidget);
      final trend = tester.getTopLeft(find.text('Sales Trend (PKR, 7 Days)')).dy;
      final card = tester.getTopLeft(find.text('Next 7 Days (AI Forecast)')).dy;
      final breakdown = tester.getTopLeft(find.text('Fuel Breakdown')).dy;
      expect(trend < card && card < breakdown, isTrue);

      session.signOut();
      await tester.pumpWidget(const SizedBox());
      await tester.pump();
    });

    testWidgets('the demo Dashboard has no forecast card', (tester) async {
      tester.view.physicalSize = const Size(1200, 2400);
      tester.view.devicePixelRatio = 2;
      addTearDown(tester.view.reset);
      final demo = AppSession()..signInDemo(email: 'owner@example.com');
      addTearDown(demo.dispose);
      await tester.pumpWidget(AppSessionScope(session: demo, child: const MaterialApp(home: MainTabsFlow())));
      await tester.pumpAndSettle();
      expect(find.byType(ForecastCard), findsNothing);
      expect(find.text('Fuel Breakdown'), findsOneWidget);
    });
  });
}
