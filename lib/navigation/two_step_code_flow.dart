import 'package:flutter/material.dart';
import '../screens/two_step_code_screen.dart';
import '../state/app_session.dart';
import 'main_tabs_flow.dart';
import 'route_guard.dart';
import 'server_action.dart';

/// Pushed by LoginFlow when the owner's password was right and they have
/// two-step login on. Verify goes through AppSession.signInWithCode: a
/// wrong or expired code shows the server's message and stays here; the
/// right one opens the main tabs with nothing behind them. Going back
/// forgets the waiting sign-in, so it starts again with the password.
class TwoStepCodeFlow extends StatelessWidget {
  const TwoStepCodeFlow({super.key});

  @override
  Widget build(BuildContext context) {
    return PopScope(
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) AppSessionScope.read(context).cancelTwoStep();
      },
      child: TwoStepCodeScreen(
        onBack: () => Navigator.of(context).maybePop(),
        onVerify: (code) async {
          // Guarded so a double tap on Verify sends one code, not two.
          if (!isTopRoute(context)) return;
          final session = AppSessionScope.read(context);
          final signedIn = await runServerAction(context, () => session.signInWithCode(code));
          if (!signedIn || !context.mounted || !session.isSignedIn) return;
          Navigator.of(context).pushAndRemoveUntil(
            MaterialPageRoute(builder: (context) => const MainTabsFlow()),
            (route) => false,
          );
        },
      ),
    );
  }
}
