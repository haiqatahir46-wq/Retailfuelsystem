import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:petrolpump_flutter/data/demo_stations.dart';
import 'package:petrolpump_flutter/models/sales.dart';
import 'package:petrolpump_flutter/models/station.dart';
import 'package:petrolpump_flutter/navigation/main_tabs_flow.dart';
import 'package:petrolpump_flutter/screens/help_center_screen.dart';
import 'package:petrolpump_flutter/screens/login_screen.dart';
import 'package:petrolpump_flutter/screens/select_station_screen.dart';
import 'package:petrolpump_flutter/screens/server_address_dialog.dart';
import 'package:petrolpump_flutter/screens/signup_screen.dart';
import 'package:petrolpump_flutter/screens/stations_screen.dart';
import 'package:petrolpump_flutter/screens/two_step_code_screen.dart';
import 'package:petrolpump_flutter/screens/two_step_settings_screen.dart';
import 'package:petrolpump_flutter/state/app_session.dart';
import 'package:petrolpump_flutter/widgets/app_top_bar.dart';
import 'package:petrolpump_flutter/widgets/sales_report_widgets.dart';

/// What a screen reader is told, and how big the tap targets are.

Future<void> _pump(WidgetTester tester, Widget home) async {
  tester.view.physicalSize = const Size(1200, 2400);
  tester.view.devicePixelRatio = 2;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(home);
  await tester.pumpAndSettle();
}

/// The button node a Semantics widget labelled [label] makes (a fuel chip,
/// not the grade's name on a nozzle card).
Finder _button(String label) =>
    find.byWidgetPredicate((w) => w is Semantics && w.properties.button == true && w.properties.label == label);

Future<void> _pumpTabs(WidgetTester tester) async {
  final session = AppSession()..signInDemo(email: 'owner@example.com');
  addTearDown(session.dispose);
  await _pump(tester, AppSessionScope(session: session, child: const MaterialApp(home: MainTabsFlow())));
}

void main() {
  testWidgets('the bottom nav says which tab is selected, and follows a tap', (tester) async {
    final semantics = tester.ensureSemantics();
    await _pumpTabs(tester);

    expect(
      tester.getSemantics(find.bySemanticsLabel('Dashboard')),
      containsSemantics(label: 'Dashboard', isButton: true, isSelected: true, hasTapAction: true),
    );
    expect(tester.getSemantics(find.bySemanticsLabel('Stock')), containsSemantics(isButton: true, isSelected: false));

    await tester.tap(find.text('Stock'));
    await tester.pumpAndSettle();
    expect(tester.getSemantics(find.bySemanticsLabel('Stock')), containsSemantics(isSelected: true));
    expect(tester.getSemantics(find.bySemanticsLabel('Dashboard')), containsSemantics(isSelected: false));
    semantics.dispose();
  });

  testWidgets('the Nozzles fuel chips are buttons that say which grade is selected', (tester) async {
    final semantics = tester.ensureSemantics();
    await _pumpTabs(tester);
    await tester.tap(find.text('Nozzles'));
    await tester.pumpAndSettle();

    expect(tester.getSemantics(_button('Petrol')), containsSemantics(label: 'Petrol', isButton: true, isSelected: true));
    await tester.tap(_button('Diesel'));
    await tester.pumpAndSettle();
    expect(tester.getSemantics(_button('Diesel')), containsSemantics(isButton: true, isSelected: true));
    expect(tester.getSemantics(_button('Petrol')), containsSemantics(isSelected: false));
    semantics.dispose();
  });

  testWidgets('a drill-down\'s back arrow is a "Back" button', (tester) async {
    final semantics = tester.ensureSemantics();
    var backs = 0;
    await _pump(tester, MaterialApp(home: HelpCenterScreen(onBack: () => backs++)));

    expect(find.byTooltip('Back'), findsOneWidget);
    expect(
      tester.getSemantics(find.byTooltip('Back')),
      containsSemantics(tooltip: 'Back', isButton: true, hasTapAction: true),
    );
    await tester.tap(find.byTooltip('Back'));
    expect(backs, 1);
    semantics.dispose();
  });

  testWidgets('Signup\'s round back button is a "Back" button', (tester) async {
    final semantics = tester.ensureSemantics();
    var backs = 0;
    await _pump(
      tester,
      MaterialApp(
        home: SignupScreen(
          onBack: () => backs++,
          onCreateAccount: ({
            required usernameOrGmail,
            required password,
            required dateOfBirth,
            required stationName,
            required stationCount,
          }) {},
        ),
      ),
    );

    expect(tester.getSemantics(find.bySemanticsLabel('Back')), containsSemantics(isButton: true, hasTapAction: true));
    tester.semantics.tap(find.semantics.byLabel('Back'));
    expect(backs, 1);
    semantics.dispose();
  });

  testWidgets('the pencils are named, with 48dp tap targets', (tester) async {
    await _pump(
      tester,
      MaterialApp(
        home: SelectStationScreen(
          stations: demoStations,
          selectedStationId: demoStations.first.id,
          onStationSelected: (_) {},
          onEditStation: (_) {},
          onAddStation: () {},
        ),
      ),
    );
    expect(find.byTooltip('Edit location'), findsNWidgets(demoStations.length));
    expect(tester.getSize(find.byTooltip('Edit location').first), const Size(48, 48));
  });

  testWidgets("the Add Station tab's Suspend, Reactivate and Add are 48dp buttons, and only the owner's", (tester) async {
    final stations = [
      demoStations[0],
      demoStations[1].copyWith(status: StationStatus.suspended),
      const Station(id: 'new', name: 'New', status: StationStatus.pending),
    ];
    Widget screen({required bool owner}) => MaterialApp(
          home: StationsScreen(
            stationName: 'Test',
            stations: stations,
            currentStationId: stations.first.id,
            onNavTap: (_) {},
            onAddStation: owner ? () {} : null,
            onSetSuspended: owner ? (_, _) {} : null,
          ),
        );

    await _pump(tester, screen(owner: true));
    for (final label in ['Suspend', 'Reactivate', '+ Add Station']) {
      final button = find.ancestor(of: find.text(label), matching: find.byWidgetPredicate((w) => w is ButtonStyleButton));
      expect(button, findsOneWidget, reason: label);
      expect(tester.getSize(button).height, greaterThanOrEqualTo(48), reason: label);
    }
    // One Suspend (the active station), none for the one still being set up.
    expect(find.text('Setup pending'), findsOneWidget);
    expect(find.text('Suspend'), findsOneWidget);

    // A Station ID sign-in sees the stations, not the owner's buttons.
    await _pump(tester, screen(owner: false));
    expect(find.text('Your Stations (3)'), findsOneWidget);
    for (final label in ['Suspend', 'Reactivate', '+ Add Station']) {
      expect(find.text(label), findsNothing, reason: label);
    }
  });

  testWidgets("Login's Owner / Station ID switch says which is chosen, with 48dp tap targets", (tester) async {
    final semantics = tester.ensureSemantics();
    await _pump(tester, MaterialApp(home: LoginScreen(onSignIn: (_, _) {}, onStationSignIn: (_, _) {})));

    // A screen reader hears the two halves as a pair of options, one chosen
    // (like radio buttons).
    Finder segment(String label) => find.ancestor(of: find.text(label), matching: find.byType(InkWell)).first;
    expect(
      tester.getSemantics(segment('Owner')),
      containsSemantics(isButton: true, isChecked: true, isInMutuallyExclusiveGroup: true, hasTapAction: true),
    );
    expect(tester.getSemantics(segment('Station ID')), containsSemantics(isButton: true, isChecked: false));
    expect(tester.getSize(segment('Owner')).height, greaterThanOrEqualTo(48));
    expect(tester.getSize(segment('Station ID')).height, greaterThanOrEqualTo(48));

    await tester.tap(find.text('Station ID'));
    await tester.pumpAndSettle();
    expect(tester.getSemantics(segment('Station ID')), containsSemantics(isChecked: true));
    expect(tester.getSemantics(segment('Owner')), containsSemantics(isChecked: false));
    semantics.dispose();
  });

  testWidgets('without a station sign-in, Login has no switch', (tester) async {
    await _pump(tester, MaterialApp(home: LoginScreen(onSignIn: (_, _) {})));
    expect(find.byType(SegmentedButton<SignInMode>), findsNothing);
    expect(find.text('Email / Username'), findsOneWidget);
  });

  testWidgets('Select Station without the owner tools has no pencils and no Add Station', (tester) async {
    await _pump(
      tester,
      MaterialApp(
        home: SelectStationScreen(
          stations: [demoStations.last],
          selectedStationId: demoStations.last.id,
          onStationSelected: (_) {},
        ),
      ),
    );
    expect(find.text(demoStations.last.name), findsOneWidget);
    expect(find.byTooltip('Edit location'), findsNothing);
    expect(find.text('+ Add Station'), findsNothing);
  });

  testWidgets("Login's Server address link is a 48dp button that says which server", (tester) async {
    final semantics = tester.ensureSemantics();
    var taps = 0;
    await _pump(
      tester,
      MaterialApp(
        home: LoginScreen(
          onSignIn: (_, _) {},
          serverAddress: 'https://abroad.trycloudflare.com',
          onServerAddressTap: () => taps++,
        ),
      ),
    );
    final link = find.byKey(const ValueKey('server-address-button'));
    await tester.ensureVisible(link);
    await tester.pumpAndSettle();
    expect(tester.getSize(link).height, greaterThanOrEqualTo(48));
    expect(
      tester.getSemantics(link),
      containsSemantics(label: 'Server address: https://abroad.trycloudflare.com', isButton: true, hasTapAction: true),
    );
    await tester.tap(link);
    expect(taps, 1);
    semantics.dispose();
  });

  testWidgets('without onServerAddressTap, Login has no Server address link', (tester) async {
    await _pump(tester, MaterialApp(home: LoginScreen(onSignIn: (_, _) {})));
    expect(find.byKey(const ValueKey('server-address-button')), findsNothing);
  });

  testWidgets('the code screen has a "Back" button and a 48dp Verify', (tester) async {
    final semantics = tester.ensureSemantics();
    var backs = 0;
    await _pump(tester, MaterialApp(home: TwoStepCodeScreen(onVerify: (_) {}, onBack: () => backs++)));
    expect(tester.getSemantics(find.byTooltip('Back')), containsSemantics(isButton: true, hasTapAction: true));
    await tester.tap(find.byTooltip('Back'));
    expect(backs, 1);
    expect(tester.getSize(find.widgetWithText(ElevatedButton, 'Verify')).height, greaterThanOrEqualTo(48));
    semantics.dispose();
  });

  testWidgets("Two-step login's QR code is named, and its buttons are 48dp", (tester) async {
    final semantics = tester.ensureSemantics();
    await _pump(
      tester,
      MaterialApp(
        home: TwoStepSettingsScreen(
          enabled: false,
          setupSecret: 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP',
          setupUri: 'otpauth://totp/PARCO%20Fuel%20System%3Aowner?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP',
          onEnable: (_) {},
        ),
      ),
    );
    expect(find.bySemanticsLabel('QR code for your authenticator app'), findsOneWidget);
    // OutlinedButton.icon is a subclass, which find.widgetWithText's exact type misses.
    final copyKey = find.ancestor(of: find.text('Copy key'), matching: find.byWidgetPredicate((w) => w is OutlinedButton));
    expect(tester.getSize(copyKey).height, greaterThanOrEqualTo(48));
    expect(tester.getSize(find.widgetWithText(ElevatedButton, 'Turn on')).height, greaterThanOrEqualTo(48));

    // Turning it off: the password's eye is a named 48dp button.
    await _pump(tester, MaterialApp(home: TwoStepSettingsScreen(enabled: true, onDisable: (_, _) {})));
    expect(tester.getSize(find.byTooltip('Show password')), const Size(48, 48));
    await tester.tap(find.byTooltip('Show password'));
    await tester.pump();
    expect(find.byTooltip('Hide password'), findsOneWidget);
    expect(
      tester.getSize(find.widgetWithText(OutlinedButton, 'Turn off two-step login')).height,
      greaterThanOrEqualTo(48),
    );
    semantics.dispose();
  });

  testWidgets('Copy key puts the plain key on the clipboard, without the spaces shown', (tester) async {
    String? copied;
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'Clipboard.setData') copied = (call.arguments as Map)['text'] as String?;
      return null;
    });
    addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, null));
    await _pump(
      tester,
      const MaterialApp(
        home: TwoStepSettingsScreen(enabled: false, setupSecret: 'ABCDEFGHIJ', setupUri: 'otpauth://totp/x?secret=ABCDEFGHIJ'),
      ),
    );
    expect(find.text('ABCD EFGH IJ'), findsOneWidget);
    await tester.tap(find.text('Copy key'));
    await tester.pump();
    expect(copied, 'ABCDEFGHIJ');
    expect(find.text('Key copied. Paste it into your authenticator app.'), findsOneWidget);
  });

  testWidgets("the Server address dialog's buttons are 48dp", (tester) async {
    await _pump(
      tester,
      MaterialApp(
        home: Builder(
          builder: (context) => TextButton(
            onPressed: () => showDialog<void>(
              context: context,
              builder: (_) => const ServerAddressDialog(current: 'https://old.trycloudflare.com', isCustom: true),
            ),
            child: const Text('open'),
          ),
        ),
      ),
    );
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    for (final label in ['Use default', 'Cancel', 'Save']) {
      expect(tester.getSize(find.widgetWithText(TextButton, label)).height, greaterThanOrEqualTo(48), reason: label);
    }
  });

  testWidgets('the period dropdown and the tappable station row are at least 48dp tall', (tester) async {
    await _pump(
      tester,
      MaterialApp(
        home: Scaffold(
          body: Column(
            children: [
              PeriodDropdown(period: SalesReportPeriod.today, onChanged: (_) {}),
              StationRow(stationName: 'Test', onTap: () {}),
            ],
          ),
        ),
      ),
    );
    expect(tester.getSize(find.byType(PeriodDropdown)).height, greaterThanOrEqualTo(48));
    expect(tester.getSize(find.byType(StationRow)).height, greaterThanOrEqualTo(48));
  });
}
