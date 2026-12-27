import 'dart:async';
import 'package:flutter/material.dart';
import '../screens/splash_screen.dart';
import '../state/app_session.dart';
import 'login_flow.dart';
import 'main_tabs_flow.dart';

/// App entry point's first screen. Shows SplashScreen, then moves on by
/// itself after a short delay - tapping "Get Started" on the splash skips
/// the wait instead of making the user sit through it. It moves on to the
/// owner's stations when a sign-in kept with Remember me still works
/// (AppSession.startUpResult), and to LoginFlow otherwise.
class SplashFlow extends StatefulWidget {
  @override
  State<SplashFlow> createState() => _SplashFlowState();

  const SplashFlow({super.key});
}

class _SplashFlowState extends State<SplashFlow> {
  Timer? _autoAdvance;

  // Set by the first of the timer and the "Get Started" tap, so a tap that
  // lands just as the timer fires can't push Login twice.
  bool _navigated = false;

  @override
  void initState() {
    super.initState();
    _autoAdvance = Timer(const Duration(seconds: 3), _moveOn);
  }

  @override
  void dispose() {
    _autoAdvance?.cancel();
    super.dispose();
  }

  Future<void> _moveOn() async {
    _autoAdvance?.cancel();
    if (!mounted || _navigated) return;
    _navigated = true;
    // At most a few seconds more: a slow network, or a device whose secure
    // storage doesn't answer, sends the owner to Login rather than leaving
    // them on the splash.
    final resumed = await AppSessionScope.read(context).startUpResult.timeout(
          const Duration(seconds: 8),
          onTimeout: () => false,
        );
    if (!mounted) return;
    // pushReplacement, not push: the splash screen should never be
    // reachable again via the back button once we've moved past it.
    Navigator.of(context).pushReplacement(
      MaterialPageRoute(builder: (context) => resumed ? const MainTabsFlow() : const LoginFlow()),
    );
  }

  @override
  Widget build(BuildContext context) {
    return SplashScreen(onGetStarted: _moveOn);
  }
}
