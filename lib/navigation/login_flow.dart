import 'package:flutter/material.dart';
import '../screens/login_screen.dart';
import '../screens/server_address_dialog.dart';
import '../state/app_session.dart';
import 'main_tabs_flow.dart';
import 'route_guard.dart';
import 'server_action.dart';
import 'signup_flow.dart';
import 'two_step_code_flow.dart';

/// Login screen, wrapped so its callbacks have a `context` with a
/// Navigator to push through. Stateless - it only routes onward, no local
/// state of its own.
///
/// Sign In goes through AppSession.signIn: with the server, the email and
/// password are checked against the users table and the owner's data is
/// loaded, and a wrong password (or an unreachable server) shows the
/// server's message instead of moving on; on demo data any login is the
/// demo account. The Station ID side goes through AppSession.signInStation
/// the same way, and opens that one station. An owner with two-step login
/// on gets the code screen (TwoStepCodeFlow) after the password.
///
/// With the server, "Server address" picks the server to sign in to, such
/// as the https:// address of the PARCO server's secure tunnel, for an
/// owner in another country (AppSession.setServerAddress).
class LoginFlow extends StatelessWidget {
  @override
  Widget build(BuildContext context) {
    final session = AppSessionScope.of(context);

    Future<void> signInWith(Future<void> Function(AppSession session) signIn) async {
      if (!isTopRoute(context)) return;
      final signedIn = await runServerAction(context, () => signIn(session));
      if (!signedIn || !context.mounted) return;
      if (session.awaitingTwoStepCode) {
        Navigator.of(context).push(
          MaterialPageRoute(builder: (context) => const TwoStepCodeFlow()),
        );
        return;
      }
      if (!session.isSignedIn) return;
      Navigator.of(context).pushReplacement(
        MaterialPageRoute(builder: (context) => const MainTabsFlow()),
      );
    }

    Future<void> changeServer() async {
      if (!isTopRoute(context)) return;
      final current = session.serverAddress;
      if (current == null) return;
      final choice = await showDialog<ServerAddressChoice>(
        context: context,
        builder: (context) => ServerAddressDialog(current: current, isCustom: session.hasSavedServerAddress),
      );
      if (choice == null || !context.mounted) return;
      final changed = await session.setServerAddress(choice.address);
      if (!changed || !context.mounted) return;
      ScaffoldMessenger.maybeOf(context)
        ?..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(content: Text('Signing in to ${session.serverAddress}')));
    }

    return LoginScreen(
      serverAddress: session.canChangeServer ? session.serverAddress : null,
      onServerAddressTap: session.canChangeServer ? changeServer : null,
      // Remember me keeps the sign-in on this device (AppSession.keepSignedIn).
      rememberMe: session.keepSignedIn,
      onRememberMeChanged: session.usesServer ? (keep) => session.keepSignedIn = keep : null,
      onSignIn: (email, password) => signInWith((s) => s.signIn(email: email, password: password)),
      onStationSignIn: (stationId, password) =>
          signInWith((s) => s.signInStation(stationId: stationId, password: password)),
      onCreateAccount: () {
        if (!isTopRoute(context)) return;
        Navigator.of(context).push(
          MaterialPageRoute(builder: (context) => const SignupFlow()),
        );
      },
      // TODO: no password-reset flow/screen exists yet.
      onForgotPassword: null,
    );
  }

  const LoginFlow({super.key});
}

/// Every Log Out button ends here: forgets the session (and, with the
/// server, ends it there in the background), then returns to Login with
/// nothing behind it, so back can't reopen a signed-out screen.
/// Any SnackBar still showing goes too: it belongs to the old session (the
/// app-wide ScaffoldMessenger would otherwise carry "Petrol threshold
/// set..." onto Login).
void logOut(BuildContext context) {
  ScaffoldMessenger.maybeOf(context)?.clearSnackBars();
  AppSessionScope.read(context).signOut();
  Navigator.of(context).pushAndRemoveUntil(
    MaterialPageRoute(builder: (context) => const LoginFlow()),
    (route) => false,
  );
}
