import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:petrolpump_flutter/navigation/login_flow.dart';
import 'package:petrolpump_flutter/navigation/main_tabs_flow.dart';
import 'package:petrolpump_flutter/navigation/signup_flow.dart';
import 'package:petrolpump_flutter/screens/help_center_screen.dart';
import 'package:petrolpump_flutter/screens/login_screen.dart';
import 'package:petrolpump_flutter/screens/logs_screen.dart';
import 'package:petrolpump_flutter/screens/profile_screen.dart';
import 'package:petrolpump_flutter/screens/settings_screen.dart';
import 'package:petrolpump_flutter/screens/threshold_screen.dart';
import 'package:petrolpump_flutter/state/app_session.dart';
import 'package:petrolpump_flutter/widgets/app_bottom_nav_bar.dart';
import 'package:petrolpump_flutter/widgets/app_text_field.dart';

/// The main tabs for a signed-in demo session, pushed on top of a plain
/// home page so a test can tell "back went to Dashboard" from "back left
/// the tabs".
Widget _app(AppSession session) {
  return AppSessionScope(
    session: session,
    child: MaterialApp(
      home: Builder(
        builder: (context) => Scaffold(
          body: Center(
            child: TextButton(
              onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const MainTabsFlow())),
              child: const Text('Open tabs'),
            ),
          ),
        ),
      ),
    ),
  );
}

/// A phone-shaped surface tall enough that the screens lay out without
/// scrolling past what a test taps.
void _useTallSurface(WidgetTester tester) {
  tester.view.physicalSize = const Size(1200, 2400);
  tester.view.devicePixelRatio = 2;
  addTearDown(tester.view.reset);
}

/// Pumps the app and opens the main tabs.
Future<void> _openTabs(WidgetTester tester, AppSession session) async {
  _useTallSurface(tester);
  await tester.pumpWidget(_app(session));
  await tester.tap(find.text('Open tabs'));
  await tester.pumpAndSettle();
}

Future<void> _goToTab(WidgetTester tester, String label) async {
  await tester.tap(find.text(label));
  await tester.pumpAndSettle();
}

/// The text field under an AppTextField with this [label].
Finder _field(String label) =>
    find.descendant(of: find.widgetWithText(AppTextField, label), matching: find.byType(EditableText));

void main() {
  late AppSession session;
  setUp(() => session = AppSession()..signInDemo(email: 'owner@example.com'));
  tearDown(() => session.dispose());

  testWidgets('signing in on Login opens the demo station\'s Dashboard', (tester) async {
    _useTallSurface(tester);
    final fresh = AppSession();
    addTearDown(fresh.dispose);
    await tester.pumpWidget(AppSessionScope(session: fresh, child: const MaterialApp(home: LoginFlow())));

    await tester.enterText(_field('Email / Username'), 'amir@gmail.com');
    await tester.enterText(_field('Password'), 'secret123');
    await tester.tap(find.widgetWithText(ElevatedButton, 'Sign In'));
    await tester.pumpAndSettle();

    expect(find.byType(LoginScreen), findsNothing);
    expect(find.byType(MainTabsFlow), findsOneWidget);
    expect(find.text('Overview'), findsOneWidget);
    expect(find.text('Amir Filling, Pattoki'), findsOneWidget);
    expect(find.text('Revenue Today (PKR)'), findsOneWidget);
    expect(find.text('1,512,000'), findsOneWidget);
    expect(fresh.owner!.email, 'amir@gmail.com');
  });

  testWidgets("signing in with a Station ID opens that station only, without the owner's tools", (tester) async {
    _useTallSurface(tester);
    final fresh = AppSession();
    addTearDown(fresh.dispose);
    await tester.pumpWidget(AppSessionScope(session: fresh, child: const MaterialApp(home: LoginFlow())));

    await tester.tap(find.text('Station ID'));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(AppTextField, 'Email / Username'), findsNothing);
    expect(find.text("Use your station's own ID and password"), findsOneWidget);

    // The ID is checked before anything is sent.
    await tester.tap(find.widgetWithText(ElevatedButton, 'Sign In'));
    await tester.pump();
    expect(find.text('Enter your station ID'), findsOneWidget);
    await tester.enterText(_field('Station ID'), 'abc');
    await tester.pump();
    expect(find.text('A station ID is a number, e.g. 34'), findsOneWidget);
    expect(fresh.isSignedIn, isFalse);

    await tester.enterText(_field('Station ID'), '2');
    await tester.enterText(_field('Password'), 'Station-Pass');
    await tester.tap(find.widgetWithText(ElevatedButton, 'Sign In'));
    await tester.pumpAndSettle();

    expect(find.byType(MainTabsFlow), findsOneWidget);
    expect(fresh.isStationSignIn, isTrue);
    expect(fresh.stations.map((s) => s.id), ['station-2']);
    expect(find.text('Demo Station 2'), findsOneWidget);

    // The drawer names the station, not the owner's email.
    await tester.tap(find.byIcon(Icons.menu));
    await tester.pumpAndSettle();
    expect(find.text('Station ID station-2'), findsOneWidget);
    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();

    // Select Station: just this station, with no Add Station or edit pencils.
    await _goToTab(tester, 'Stock');
    await tester.tap(find.text('Demo Station 2'));
    await tester.pumpAndSettle();
    expect(find.text('Select Station'), findsOneWidget);
    expect(find.text('Amir Filling, Pattoki'), findsNothing);
    expect(find.text('+ Add Station'), findsNothing);
    expect(find.byTooltip('Edit location'), findsNothing);
    await tester.tap(find.byIcon(Icons.arrow_back));
    await tester.pumpAndSettle();

    // Profile: no Staff Management (staff isn't part of the app).
    await _goToTab(tester, 'Dashboard');
    await tester.tap(find.byTooltip('Profile'));
    await tester.pumpAndSettle();
    expect(find.byType(ProfileScreen), findsOneWidget);
    expect(find.text('Staff Management'), findsNothing);
    expect(find.text('Help & Support'), findsOneWidget);
  });

  testWidgets('the Owner / Station ID switch keeps what was typed on each side', (tester) async {
    _useTallSurface(tester);
    final fresh = AppSession();
    addTearDown(fresh.dispose);
    await tester.pumpWidget(AppSessionScope(session: fresh, child: const MaterialApp(home: LoginFlow())));

    // An owner's failed attempt shows its errors (each the same words as
    // its field's hint)...
    await tester.tap(find.widgetWithText(ElevatedButton, 'Sign In'));
    await tester.pump();
    expect(find.text('Enter your password'), findsNWidgets(2));
    await tester.enterText(_field('Email / Username'), 'amir@gmail.com');

    // ...which don't follow onto the Station ID side, and back again the
    // email is still there.
    await tester.tap(find.text('Station ID'));
    await tester.pumpAndSettle();
    expect(find.text('Enter your password'), findsNothing);
    await tester.enterText(_field('Station ID'), '34');
    await tester.tap(find.text('Owner'));
    await tester.pumpAndSettle();
    expect(find.text('amir@gmail.com'), findsOneWidget);
    await tester.tap(find.text('Station ID'));
    await tester.pumpAndSettle();
    expect(find.text('34'), findsOneWidget);
    expect(fresh.isSignedIn, isFalse);
  });

  /// Switches the Dashboard's report period to Weekly.
  Future<void> chooseWeekly(WidgetTester tester) async {
    await tester.tap(find.byIcon(Icons.keyboard_arrow_down).last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Weekly').last);
    await tester.pumpAndSettle();
    expect(find.text('Revenue Today (PKR)'), findsNothing);
  }

  testWidgets("the Dashboard's chosen period survives switching to another tab and back", (tester) async {
    await _openTabs(tester, session);
    await chooseWeekly(tester);

    await _goToTab(tester, 'Stock');
    expect(find.text('Recent Purchased Orders'), findsOneWidget);
    await _goToTab(tester, 'Dashboard');
    expect(find.text('Revenue Today (PKR)'), findsNothing); // still Weekly
  });

  testWidgets('switching station shows that station and starts its tabs afresh', (tester) async {
    await _openTabs(tester, session);
    await chooseWeekly(tester);

    session.selectStation('station-2');
    await tester.pumpAndSettle();
    expect(find.text('Demo Station 2'), findsOneWidget);
    expect(find.text('Revenue Today (PKR)'), findsOneWidget); // back to Today
  });

  testWidgets('back on the Stock tab goes to Dashboard; back on Dashboard leaves the tabs', (tester) async {
    await _openTabs(tester, session);
    await _goToTab(tester, 'Stock');
    expect(find.text('Recent Purchased Orders'), findsOneWidget);

    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(find.byType(MainTabsFlow), findsOneWidget);
    expect(find.text('Overview'), findsOneWidget);

    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(find.byType(MainTabsFlow), findsNothing);
    expect(find.text('Open tabs'), findsOneWidget);
  });

  testWidgets('back with the drawer open on Stock closes the drawer, then goes to Dashboard', (tester) async {
    await _openTabs(tester, session);
    await _goToTab(tester, 'Stock');
    // Stock has no menu icon; the drawer opens by swiping, like this.
    tester.state<ScaffoldState>(find.byType(Scaffold)).openDrawer();
    await tester.pumpAndSettle();
    expect(find.byType(Drawer), findsOneWidget);

    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(find.byType(Drawer), findsNothing);
    expect(find.text('Recent Purchased Orders'), findsOneWidget);

    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    expect(find.text('Overview'), findsOneWidget);
  });

  testWidgets('the drawer shows the session owner and is closed after Settings -> back', (tester) async {
    await _openTabs(tester, session);
    await tester.tap(find.byIcon(Icons.menu));
    await tester.pumpAndSettle();
    expect(find.byType(Drawer), findsOneWidget);
    expect(find.text('Haiqa Tahir'), findsOneWidget);
    expect(find.text('owner@example.com'), findsOneWidget);

    await tester.tap(find.text('Settings'));
    await tester.pumpAndSettle();
    expect(find.byType(SettingsScreen), findsOneWidget);

    await tester.tap(find.byIcon(Icons.arrow_back));
    await tester.pumpAndSettle();
    expect(find.byType(SettingsScreen), findsNothing);
    expect(find.byType(Drawer), findsNothing);
    expect(find.text('Overview'), findsOneWidget);
  });

  testWidgets('a drawer item activated while the drawer is closing still works, and the tabs stay', (tester) async {
    final semantics = tester.ensureSemantics();
    await _openTabs(tester, session);
    await tester.tap(find.byIcon(Icons.menu));
    await tester.pumpAndSettle();

    // Back starts closing the drawer, which drops its history entry at
    // once. A screen reader (like a keyboard) can still activate an item
    // while it slides away; popping then would have removed the tabs' own
    // route instead of the drawer.
    await tester.binding.handlePopRoute();
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.byType(Drawer), findsOneWidget);
    tester.semantics.tap(find.semantics.byLabel('Help Center'));
    await tester.pumpAndSettle();
    expect(find.byType(HelpCenterScreen), findsOneWidget);

    await tester.tap(find.byIcon(Icons.arrow_back));
    await tester.pumpAndSettle();
    expect(find.byType(MainTabsFlow), findsOneWidget);
    expect(find.text('Overview'), findsOneWidget);
    expect(find.byType(Drawer), findsNothing);
    semantics.dispose();
  });

  testWidgets('Threshold Confirm stays open and updates Stock; its Reorder opens the Create Reorder page', (tester) async {
    await _openTabs(tester, session);
    await _goToTab(tester, 'Stock');
    await tester.tap(find.text('Set Threshold').first);
    await tester.pumpAndSettle();
    expect(find.byType(ThresholdScreen), findsOneWidget);

    // The first tank is Petrol.
    await tester.enterText(_field('Threshold (L)').first, '5000');
    await tester.tap(find.text('Confirm').first);
    await tester.pumpAndSettle();
    expect(find.text('Petrol threshold set to 5,000 L'), findsOneWidget);
    expect(find.byType(ThresholdScreen), findsOneWidget);
    expect(session.tanksFor('station-1').first.threshold, 5000);

    // Reorder opens the vehicle log form, headed Create Reorder; its back
    // arrow returns to Threshold.
    await tester.tap(find.text('Reorder').first);
    await tester.pumpAndSettle();
    expect(find.byType(LogsScreen), findsOneWidget);
    expect(find.text('Create Reorder'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.arrow_back));
    await tester.pumpAndSettle();
    expect(find.byType(ThresholdScreen), findsOneWidget);

    // Back to Stock: the new threshold is there.
    await tester.tap(find.byIcon(Icons.arrow_back));
    await tester.pumpAndSettle();
    expect(find.text('Recent Purchased Orders'), findsOneWidget);
    expect(find.text('5,000 L'), findsOneWidget);
  });

  testWidgets('Create Reorder on Stock opens the vehicle log form as its own page, and Save Log works there', (tester) async {
    await _openTabs(tester, session);
    await _goToTab(tester, 'Stock');
    await tester.tap(find.text('Create Reorder').first);
    await tester.pumpAndSettle();
    expect(find.byType(LogsScreen), findsOneWidget);
    expect(find.text('Create Reorder'), findsOneWidget);
    expect(find.text('Manual Vehicle Log'), findsNothing);
    // A page of its own, like the other drill-downs: no bottom nav.
    expect(find.byType(AppBottomNavBar), findsNothing);

    final nozzle = session.nozzlesFor('station-1').firstWhere((n) => n.fuelName == 'Petrol');
    final before = session.logsFor('station-1').length;
    final dropdowns = find.byWidgetPredicate((w) => w is DropdownButtonFormField);
    Future<void> choose(int dropdown, String option) async {
      await tester.tap(dropdowns.at(dropdown));
      await tester.pumpAndSettle();
      await tester.tap(find.text(option).last);
      await tester.pumpAndSettle();
    }

    await choose(0, 'Self');
    await choose(1, 'Petrol');
    await choose(2, nozzle.name);
    await tester.enterText(_field('Litres Dispensed (L)'), '25.4');
    await tester.ensureVisible(find.text('Save Log'));
    await tester.tap(find.text('Save Log'));
    await tester.pumpAndSettle();
    expect(find.text('Log saved: Petrol at ${nozzle.name}'), findsOneWidget);
    expect(session.logsFor('station-1'), hasLength(before + 1));

    // It stays open, like the Logs tab; back returns to Stock.
    expect(find.text('Create Reorder'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.arrow_back));
    await tester.pumpAndSettle();
    expect(find.text('Recent Purchased Orders'), findsOneWidget);
  });

  /// Sets Petrol's threshold on Stock -> Set Threshold, so its SnackBar is
  /// showing, then goes back to Stock.
  Future<void> showThresholdSnackBar(WidgetTester tester) async {
    await _goToTab(tester, 'Stock');
    await tester.tap(find.text('Set Threshold').first);
    await tester.pumpAndSettle();
    await tester.enterText(_field('Threshold (L)').first, '5000');
    await tester.tap(find.text('Confirm').first);
    await tester.pumpAndSettle();
    await tester.tap(find.byIcon(Icons.arrow_back));
    await tester.pumpAndSettle();
    expect(find.text('Petrol threshold set to 5,000 L'), findsOneWidget);
  }

  testWidgets("a SnackBar doesn't follow the owner onto Login after logging out", (tester) async {
    await _openTabs(tester, session);
    await showThresholdSnackBar(tester);

    await _goToTab(tester, 'Dashboard');
    await tester.tap(find.byIcon(Icons.menu));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Log Out'));
    await tester.pumpAndSettle();
    expect(find.byType(LoginScreen), findsOneWidget);
    expect(find.text('Petrol threshold set to 5,000 L'), findsNothing);
  });

  testWidgets("a SnackBar doesn't follow onto another station's tabs", (tester) async {
    await _openTabs(tester, session);
    await showThresholdSnackBar(tester);

    await tester.tap(find.text('Amir Filling, Pattoki')); // Stock's station row
    await tester.pumpAndSettle();
    await tester.tap(find.text('Demo Station 2'));
    await tester.pumpAndSettle();
    expect(session.currentStationId, 'station-2');
    expect(find.text('Petrol threshold set to 5,000 L'), findsNothing);
  });

  testWidgets('a tab tapped on Profile lands the main tabs on that tab', (tester) async {
    await _openTabs(tester, session);
    // From Nozzles' avatar: Profile's bar shows the tab it came from.
    await _goToTab(tester, 'Nozzles');
    await tester.tap(find.byTooltip('Profile'));
    await tester.pumpAndSettle();
    expect(find.byType(ProfileScreen), findsOneWidget);
    expect(tester.getSemantics(find.bySemanticsLabel('Nozzles')), containsSemantics(isSelected: true));

    await tester.tap(find.text('Stock'));
    await tester.pumpAndSettle();
    expect(find.byType(ProfileScreen), findsNothing);
    expect(find.byType(MainTabsFlow), findsOneWidget);
    expect(find.text('Recent Purchased Orders'), findsOneWidget);
  });

  testWidgets('logging out from the drawer clears the session and lands on Login', (tester) async {
    await _openTabs(tester, session);
    await tester.tap(find.byIcon(Icons.menu));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Log Out'));
    await tester.pumpAndSettle();

    expect(session.isSignedIn, isFalse);
    expect(find.byType(LoginScreen), findsOneWidget);
    expect(find.byType(MainTabsFlow), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('signup goes straight to the main tabs; its stations, plus one added there, have none of the demo data', (tester) async {
    _useTallSurface(tester);
    final fresh = AppSession();
    addTearDown(fresh.dispose);
    await tester.pumpWidget(AppSessionScope(session: fresh, child: const MaterialApp(home: SignupFlow())));

    await tester.enterText(_field('Username or Gmail'), 'amir@gmail.com');
    await tester.enterText(_field('Password'), 'secret123');
    await tester.enterText(_field('Name of Station'), '   ');
    await tester.enterText(_field('No. of Stations'), '2');
    await tester.tap(find.widgetWithText(ElevatedButton, 'Create Account'));
    await tester.pumpAndSettle();

    // A blank station name and no date of birth keep the form open.
    expect(find.text('Enter the station name'), findsOneWidget);
    expect(find.text('Pick your date of birth'), findsOneWidget);
    expect(fresh.isSignedIn, isFalse);

    await tester.enterText(_field('Name of Station'), 'Amir Filling');
    await tester.tap(_field('Date of Birth'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('OK'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(ElevatedButton, 'Create Account'));
    await tester.pumpAndSettle();

    // Straight to the main tabs, on the named station.
    expect(find.byType(MainTabsFlow), findsOneWidget);
    expect(find.text('Amir Filling'), findsOneWidget);
    expect(find.text('0 / 0'), findsOneWidget); // no nozzles, not station-1's 8 / 12
    expect(fresh.owner!.name, 'amir');
    expect(fresh.stations.map((s) => s.id), isNot(contains('station-1')));

    // The Add Station tab lists both, and adds another.
    await _goToTab(tester, 'Add Station');
    expect(find.text('Your Stations (2)'), findsOneWidget);
    expect(find.text('Setup pending'), findsOneWidget);
    await tester.tap(find.text('+ Add Station'));
    await tester.pumpAndSettle();
    await tester.enterText(_field('Station Name'), 'Lahore Fuels');
    await tester.enterText(_field('Station Location'), 'Lahore');
    await tester.enterText(_field('Petrol').first, '2'); // nozzles
    await tester.enterText(_field('Petrol').last, '20000'); // capacity
    await tester.tap(find.widgetWithText(ElevatedButton, 'Add Station'));
    await tester.pumpAndSettle();
    expect(find.text('Your Stations (3)'), findsOneWidget);
    expect(find.text('Lahore Fuels'), findsOneWidget);

    await _goToTab(tester, 'Stock');
    expect(find.text('No tanks set up for this station yet.'), findsOneWidget);
    expect(find.text('No purchase orders for this station yet.'), findsOneWidget);

    // Every station, the added one included, is on the switcher.
    await tester.tap(find.text('Amir Filling'));
    await tester.pumpAndSettle();
    expect(find.text('Station 2'), findsOneWidget);
    await tester.tap(find.text('Lahore Fuels'));
    await tester.pumpAndSettle();
    expect(find.text('Lahore Fuels'), findsOneWidget);
    // Its Petrol tank: full (current volume = capacity), with the default
    // threshold of a quarter of it.
    expect(find.text('20,000 L'), findsNWidgets(2));
    expect(find.text('5,000 L'), findsOneWidget);
  });

  /// The Suspend / Reactivate button on the Add Station tab's card for the
  /// [index]th station.
  Finder cardButton(String label, int index) => find.widgetWithText(OutlinedButton, label).at(index);

  testWidgets('Add Station tab: suspending a sold station asks first, and it can be made active again', (tester) async {
    await _openTabs(tester, session);
    await _goToTab(tester, 'Add Station');
    expect(find.text('Your Stations (2)'), findsOneWidget);
    expect(find.text('Active'), findsNWidgets(2));

    // Cancel changes nothing.
    await tester.tap(cardButton('Suspend', 1));
    await tester.pumpAndSettle();
    expect(find.text('Suspend Demo Station 2?'), findsOneWidget);
    await tester.tap(find.widgetWithText(TextButton, 'Cancel'));
    await tester.pumpAndSettle();
    expect(session.stationById('station-2')!.isSuspended, isFalse);

    await tester.tap(cardButton('Suspend', 1));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(TextButton, 'Suspend'));
    await tester.pumpAndSettle();
    expect(find.text('Demo Station 2 suspended'), findsOneWidget);
    expect(session.stationById('station-2')!.isSuspended, isTrue);
    expect(find.text('Suspended'), findsOneWidget);
    expect(find.widgetWithText(OutlinedButton, 'Reactivate'), findsOneWidget);
    expect(session.currentStationId, 'station-1'); // it wasn't the one open

    // The last station that isn't suspended can't be: it says why, without asking.
    await tester.tap(cardButton('Suspend', 0));
    await tester.pumpAndSettle();
    expect(find.text('Suspend Amir Filling, Pattoki?'), findsNothing);
    expect(find.text("You can't suspend all your stations. Keep at least one active."), findsOneWidget);
    expect(session.stationById('station-1')!.isSuspended, isFalse);

    // A suspended station isn't on the switcher.
    await _goToTab(tester, 'Dashboard');
    await tester.tap(find.text('Amir Filling, Pattoki'));
    await tester.pumpAndSettle();
    expect(find.text('Select Station'), findsOneWidget);
    expect(find.text('Demo Station 2'), findsNothing);
    await tester.tap(find.byIcon(Icons.arrow_back));
    await tester.pumpAndSettle();

    await _goToTab(tester, 'Add Station');
    await tester.tap(cardButton('Reactivate', 0));
    await tester.pumpAndSettle();
    expect(find.text('Demo Station 2 is active again'), findsOneWidget);
    expect(session.stationById('station-2')!.isSuspended, isFalse);
    expect(find.text('Active'), findsNWidgets(2));
  });

  testWidgets('suspending the station that is open switches the tabs to another one', (tester) async {
    await _openTabs(tester, session);
    await _goToTab(tester, 'Add Station');
    await tester.tap(cardButton('Suspend', 0));
    await tester.pumpAndSettle();
    expect(find.text('Suspend Amir Filling, Pattoki?'), findsOneWidget);
    await tester.tap(find.widgetWithText(TextButton, 'Suspend'));
    await tester.pumpAndSettle();

    expect(session.currentStationId, 'station-2');
    expect(find.text('Amir Filling, Pattoki suspended'), findsOneWidget);
    // Still on the Add Station tab, now for Demo Station 2.
    expect(find.text('Your Stations (2)'), findsOneWidget);
    expect(find.text('Demo Station 2'), findsWidgets);
    expect(find.widgetWithText(OutlinedButton, 'Reactivate'), findsOneWidget);
  });

  testWidgets("a Station ID sign-in's Add Station tab lists its station without the owner's buttons", (tester) async {
    final station = AppSession()..signInStationDemo(stationId: '1');
    addTearDown(station.dispose);
    await _openTabs(tester, station);
    await _goToTab(tester, 'Add Station');
    expect(find.text('Your Stations (1)'), findsOneWidget);
    expect(find.textContaining('Only the owner can add or suspend stations.'), findsOneWidget);
    for (final label in ['Suspend', 'Reactivate', '+ Add Station']) {
      expect(find.text(label), findsNothing, reason: label);
    }
  });
}
