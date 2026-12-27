import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:petrolpump_flutter/navigation/login_flow.dart';
import 'package:petrolpump_flutter/navigation/main_tabs_flow.dart';
import 'package:petrolpump_flutter/navigation/profile_flow.dart';
import 'package:petrolpump_flutter/screens/login_screen.dart';
import 'package:petrolpump_flutter/screens/server_address_dialog.dart';
import 'package:petrolpump_flutter/screens/two_step_code_screen.dart';
import 'package:petrolpump_flutter/screens/two_step_settings_screen.dart';
import 'package:petrolpump_flutter/services/api_client.dart';
import 'package:petrolpump_flutter/state/app_session.dart';
import 'package:petrolpump_flutter/widgets/app_text_field.dart';
import 'package:qr_flutter/qr_flutter.dart';

import 'support/fake_api_server.dart';

/// Signing in from another country: the server address on Login, the code
/// after the password, and Profile -> Two-step login, all against the fake
/// server (lib's own flows and screens, no network).

void _useTallSurface(WidgetTester tester) {
  tester.view.physicalSize = const Size(1200, 2400);
  tester.view.devicePixelRatio = 2;
  addTearDown(tester.view.reset);
}

/// The text field under an AppTextField with this [label].
Finder _field(String label) =>
    find.descendant(of: find.widgetWithText(AppTextField, label), matching: find.byType(EditableText));

/// A session on the fake server, with the address saved in memory. Signed
/// out (and its refresh timer stopped) when the test ends: the tree is
/// unmounted first, as a pending timer would fail the test.
AppSession _serverSession(WidgetTester tester, FakeApiServer server, {MemoryAddressStore? store}) {
  final session = AppSession(api: server.api(), addressStore: store ?? MemoryAddressStore());
  addTearDown(session.dispose);
  return session;
}

Future<void> _end(WidgetTester tester, AppSession session) async {
  session.signOut();
  await tester.pumpWidget(const SizedBox());
  await tester.pump();
}

Future<void> _signIn(WidgetTester tester) async {
  await tester.enterText(_field('Email / Username'), 'owner@parco.example');
  await tester.enterText(_field('Password'), 'test-password');
  await tester.tap(find.widgetWithText(ElevatedButton, 'Sign In'));
  await tester.pumpAndSettle();
}

void main() {
  group('Two-step login on Login', () {
    testWidgets('after the right password, the code screen; the right code opens the Dashboard', (tester) async {
      _useTallSurface(tester);
      final server = FakeApiServer()..twoStep = true;
      final session = _serverSession(tester, server);
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: LoginFlow())));

      await _signIn(tester);
      expect(find.byType(TwoStepCodeScreen), findsOneWidget);
      expect(find.text('Enter the 6-digit code'), findsOneWidget);
      expect(session.isSignedIn, isFalse);

      // The code is checked before anything is sent.
      await tester.tap(find.widgetWithText(ElevatedButton, 'Verify'));
      await tester.pump();
      expect(find.text('Enter the 6-digit code'), findsNWidgets(2)); // the heading and the error
      await tester.enterText(_field('Code'), '12345');
      await tester.pump();
      expect(find.text('The code is 6 digits, e.g. 123456'), findsOneWidget);
      expect(server.requests, isNot(contains('POST /auth/login/two-step')));

      // A wrong code: the server's message, and the screen stays.
      await tester.enterText(_field('Code'), '000000');
      await tester.tap(find.widgetWithText(ElevatedButton, 'Verify'));
      await tester.pumpAndSettle();
      expect(find.text('Wrong code. Type the 6-digit code your authenticator app shows now.'), findsOneWidget);
      expect(find.byType(TwoStepCodeScreen), findsOneWidget);

      await tester.enterText(_field('Code'), '123 456');
      await tester.tap(find.widgetWithText(ElevatedButton, 'Verify'));
      await tester.pumpAndSettle();
      expect(session.isSignedIn, isTrue);
      expect(find.byType(MainTabsFlow), findsOneWidget);
      expect(find.text('Amir Filling, Pattoki'), findsOneWidget);
      // Nothing behind the tabs: back can't reopen the code screen or Login.
      expect(Navigator.of(tester.element(find.byType(MainTabsFlow))).canPop(), isFalse);
      await _end(tester, session);
    });

    testWidgets('back from the code screen forgets the sign-in; Login starts again', (tester) async {
      _useTallSurface(tester);
      final session = _serverSession(tester, FakeApiServer()..twoStep = true);
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: LoginFlow())));
      await _signIn(tester);
      expect(session.awaitingTwoStepCode, isTrue);

      await tester.tap(find.byTooltip('Back'));
      await tester.pumpAndSettle();
      expect(find.byType(LoginScreen), findsOneWidget);
      expect(session.awaitingTwoStepCode, isFalse);

      // The phone's own back button does the same.
      await _signIn(tester);
      expect(find.byType(TwoStepCodeScreen), findsOneWidget);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(find.byType(LoginScreen), findsOneWidget);
      expect(session.awaitingTwoStepCode, isFalse);
      await _end(tester, session);
    });

    testWidgets('an owner without two-step login goes straight to the Dashboard', (tester) async {
      _useTallSurface(tester);
      final session = _serverSession(tester, FakeApiServer());
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: LoginFlow())));
      await _signIn(tester);
      expect(find.byType(TwoStepCodeScreen), findsNothing);
      expect(find.byType(MainTabsFlow), findsOneWidget);
      await _end(tester, session);
    });
  });

  group('Server address on Login', () {
    testWidgets('the link shows the server; the dialog checks, saves and resets it', (tester) async {
      _useTallSurface(tester);
      final server = FakeApiServer();
      final store = MemoryAddressStore();
      final session = _serverSession(tester, server, store: store);
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: LoginFlow())));

      final link = find.byKey(const ValueKey('server-address-button'));
      expect(find.text('Server address: http://api.test'), findsOneWidget);
      await tester.tap(link);
      await tester.pumpAndSettle();
      expect(find.byType(ServerAddressDialog), findsOneWidget);
      expect(find.text('Use default'), findsNothing); // nothing typed before

      await tester.enterText(_field('Address'), 'abroad.trycloudflare.com');
      await tester.tap(find.text('Save'));
      await tester.pumpAndSettle();
      expect(find.text('Start the address with https://'), findsOneWidget);
      expect(store.saves, 0);

      await tester.enterText(_field('Address'), 'https://abroad.trycloudflare.com/');
      await tester.tap(find.text('Save'));
      await tester.pumpAndSettle();
      expect(find.byType(ServerAddressDialog), findsNothing);
      expect(session.serverAddress, 'https://abroad.trycloudflare.com');
      expect(store.saved, 'https://abroad.trycloudflare.com');
      expect(find.text('Server address: https://abroad.trycloudflare.com'), findsOneWidget);
      expect(find.text('Signing in to https://abroad.trycloudflare.com'), findsOneWidget);

      // Signing in now goes to that server.
      await _signIn(tester);
      expect(server.origins.toSet(), {'https://abroad.trycloudflare.com'});
      expect(find.byType(MainTabsFlow), findsOneWidget);
      await _end(tester, session);
    });

    testWidgets('"Use default" forgets the typed address; Cancel changes nothing', (tester) async {
      _useTallSurface(tester);
      final store = MemoryAddressStore();
      final session = _serverSession(tester, FakeApiServer(), store: store);
      await session.setServerAddress('https://old.trycloudflare.com');
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: LoginFlow())));

      await tester.tap(find.byKey(const ValueKey('server-address-button')));
      await tester.pumpAndSettle();
      expect(tester.widget<EditableText>(_field('Address')).controller.text, 'https://old.trycloudflare.com');
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(session.serverAddress, 'https://old.trycloudflare.com');

      await tester.tap(find.byKey(const ValueKey('server-address-button')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Use default'));
      await tester.pumpAndSettle();
      expect(session.serverAddress, defaultApiBaseUrl());
      expect(store.saved, isNull);
      await _end(tester, session);
    });

    testWidgets('on demo data there is no server to choose', (tester) async {
      _useTallSurface(tester);
      final session = AppSession();
      addTearDown(session.dispose);
      await tester.pumpWidget(AppSessionScope(session: session, child: const MaterialApp(home: LoginFlow())));
      expect(find.byKey(const ValueKey('server-address-button')), findsNothing);
    });
  });

  group('Profile -> Two-step login', () {
    Future<AppSession> openProfile(WidgetTester tester, FakeApiServer server) async {
      _useTallSurface(tester);
      final session = _serverSession(tester, server);
      await session.signIn(email: 'owner@parco.example', password: 'test-password');
      await tester.pumpWidget(
        AppSessionScope(session: session, child: const MaterialApp(home: ProfileFlow(navIndex: 0))),
      );
      await tester.pumpAndSettle();
      return session;
    }

    testWidgets('turns it on with a code from the phone, and off with the password and a code', (tester) async {
      final server = FakeApiServer();
      final session = await openProfile(tester, server);

      await tester.tap(find.text('Two-step login'));
      await tester.pumpAndSettle();
      expect(find.byType(TwoStepSettingsScreen), findsOneWidget);
      expect(find.text('Two-step login is off'), findsOneWidget);

      await tester.tap(find.text('Turn on two-step login'));
      await tester.pumpAndSettle();
      expect(find.byType(QrImageView), findsOneWidget);
      expect(find.text('JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP'), findsOneWidget);

      // A wrong code: the server's message; it stays off.
      await tester.enterText(_field('Code'), '111111');
      await tester.ensureVisible(find.widgetWithText(ElevatedButton, 'Turn on'));
      await tester.tap(find.widgetWithText(ElevatedButton, 'Turn on'));
      await tester.pumpAndSettle();
      expect(find.textContaining("That code doesn't match"), findsOneWidget);
      expect(server.twoStep, isFalse);

      await tester.enterText(_field('Code'), '123456');
      await tester.tap(find.widgetWithText(ElevatedButton, 'Turn on'));
      await tester.pumpAndSettle();
      expect(server.twoStep, isTrue);
      expect(find.text('Two-step login is on'), findsOneWidget);

      // Off: a wrong password is refused, and the owner stays signed in.
      await tester.enterText(_field('Password'), 'nope');
      await tester.enterText(_field('Code'), '123456');
      await tester.tap(find.widgetWithText(OutlinedButton, 'Turn off two-step login'));
      await tester.pumpAndSettle();
      expect(find.text('Wrong password.'), findsOneWidget);
      expect(server.twoStep, isTrue);
      expect(session.isSignedIn, isTrue);

      await tester.enterText(_field('Password'), 'test-password');
      await tester.tap(find.widgetWithText(OutlinedButton, 'Turn off two-step login'));
      await tester.pumpAndSettle();
      expect(server.twoStep, isFalse);
      expect(find.text('Two-step login is off'), findsOneWidget);
      await _end(tester, session);
    });

    testWidgets("a server that can't be reached shows why, and Retry asks again", (tester) async {
      final server = FakeApiServer();
      final session = await openProfile(tester, server);
      server.token = 'someone-else'; // the next request is refused, as an expired session would be

      await tester.tap(find.text('Two-step login'));
      await tester.pumpAndSettle();
      expect(find.text('Please sign in.'), findsOneWidget);

      server.token = 'secret-token';
      await tester.tap(find.text('Retry'));
      await tester.pumpAndSettle();
      expect(find.text('Two-step login is off'), findsOneWidget);
      await _end(tester, session);
    });

    testWidgets('hidden from a station sign-in and on demo data', (tester) async {
      _useTallSurface(tester);
      final station = _serverSession(tester, FakeApiServer());
      await station.signInStation(stationId: '3', password: 'Station-Pass-3');
      await tester.pumpWidget(
        AppSessionScope(session: station, child: const MaterialApp(home: ProfileFlow(navIndex: 0))),
      );
      await tester.pumpAndSettle();
      expect(find.text('Help & Support'), findsOneWidget);
      expect(find.text('Two-step login'), findsNothing);
      await _end(tester, station);

      final demo = AppSession()..signInDemo(email: 'owner@example.com');
      addTearDown(demo.dispose);
      await tester.pumpWidget(AppSessionScope(session: demo, child: const MaterialApp(home: ProfileFlow(navIndex: 0))));
      await tester.pumpAndSettle();
      expect(find.text('Help & Support'), findsOneWidget);
      expect(find.text('Two-step login'), findsNothing);
    });
  });
}
