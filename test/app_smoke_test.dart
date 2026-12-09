import 'package:flutter_test/flutter_test.dart';
import 'package:petrolpump_flutter/main.dart';

void main() {
  testWidgets('app starts on the splash and moves on to login by itself', (tester) async {
    await tester.pumpWidget(const MyApp());
    expect(find.text('Welcome to PARCO'), findsOneWidget);

    // SplashFlow auto-advances after 3 s, once it has looked for a sign-in
    // kept with Remember me (at most 8 s more; in a test the device's secure
    // storage never answers). Running the clock past both (rather than
    // tearing the tree down) also proves their Timers don't outlive the test.
    await tester.pump(const Duration(seconds: 3));
    await tester.pump(const Duration(seconds: 8));
    await tester.pumpAndSettle();

    expect(find.text('Welcome to PARCO'), findsNothing);
    expect(find.text('Access your station operations account'), findsOneWidget);
  });
}
