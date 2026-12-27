import 'package:flutter/material.dart';
import '../screens/signup_screen.dart';
import '../state/app_session.dart';
import 'main_tabs_flow.dart';
import 'route_guard.dart';
import 'server_action.dart';

/// Signup screen, wrapped the same way as LoginFlow. Create Account creates
/// the account through the session (AppSession.signUp: the owner plus the
/// stations implied by the form) and goes straight to the main tabs, where
/// the Add Station tab lists those stations. With the server the account is
/// created in the database and signs in with an email address, so the form
/// asks for one; a refusal (e.g. the email is taken) shows the server's
/// message and stays on the form.
class SignupFlow extends StatelessWidget {
  @override
  Widget build(BuildContext context) {
    final session = AppSessionScope.read(context);
    return SignupScreen(
      requireEmail: session.usesServer,
      onBack: () => Navigator.of(context).pop(),
      onSignIn: () => Navigator.of(context).pop(), // "Already have an account?"
      onCreateAccount: ({
        required usernameOrGmail,
        required password,
        required dateOfBirth,
        required stationName,
        required stationCount,
      }) async {
        if (!isTopRoute(context)) return;
        final created = await runServerAction(
          context,
          () => session.signUp(
            usernameOrEmail: usernameOrGmail,
            password: password,
            stationName: stationName,
            stationCount: stationCount,
          ),
        );
        if (!created || !context.mounted) return;
        // pushAndRemoveUntil clears Login and Signup from the back stack:
        // once on the main tabs, back shouldn't step through the signup.
        Navigator.of(context).pushAndRemoveUntil(
          MaterialPageRoute(builder: (context) => const MainTabsFlow()),
          (route) => false,
        );
      },
    );
  }

  const SignupFlow({super.key});
}
