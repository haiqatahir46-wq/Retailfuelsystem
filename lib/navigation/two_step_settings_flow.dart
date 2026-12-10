import 'package:flutter/material.dart';
import '../screens/two_step_settings_screen.dart';
import '../services/api_client.dart';
import '../state/app_session.dart';
import 'server_action.dart';

/// Profile -> Two-step login (owners, with the server). Asks the server
/// whether two-step login is on when it opens, then turns it on (a new
/// secret for the authenticator app, confirmed by one code) or off (the
/// password and a code) through AppSession. Each step shows the server's
/// message if it's refused, and stays where it was.
class TwoStepSettingsFlow extends StatefulWidget {
  const TwoStepSettingsFlow({super.key});

  @override
  State<TwoStepSettingsFlow> createState() => _TwoStepSettingsFlowState();
}

class _TwoStepSettingsFlowState extends State<TwoStepSettingsFlow> {
  bool? _enabled;
  String? _loadError;
  TwoStepSetup? _setup;

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _retry() {
    setState(() {
      _enabled = null;
      _loadError = null;
    });
    _load();
  }

  Future<void> _load() async {
    final session = AppSessionScope.read(context);
    try {
      final enabled = await session.twoStepEnabled();
      if (mounted) setState(() => _enabled = enabled);
    } on ApiException catch (error) {
      if (mounted) setState(() => _loadError = error.message);
    }
  }

  void _say(String message) {
    ScaffoldMessenger.maybeOf(context)
      ?..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(message)));
  }

  Future<void> _startSetup() async {
    final session = AppSessionScope.read(context);
    TwoStepSetup? setup;
    final started = await runServerAction(context, () async => setup = await session.startTwoStepSetup());
    if (started && mounted) setState(() => _setup = setup);
  }

  Future<void> _enable(String code) async {
    final session = AppSessionScope.read(context);
    final enabled = await runServerAction(context, () => session.enableTwoStep(code));
    if (!enabled || !mounted) return;
    setState(() {
      _enabled = true;
      _setup = null;
    });
    _say("Two-step login is on. You'll type a code from your app each time you sign in.");
  }

  Future<void> _disable(String password, String code) async {
    final session = AppSessionScope.read(context);
    final disabled = await runServerAction(context, () => session.disableTwoStep(password: password, code: code));
    if (!disabled || !mounted) return;
    setState(() => _enabled = false);
    _say('Two-step login is off.');
  }

  @override
  Widget build(BuildContext context) {
    final setup = _setup;
    return TwoStepSettingsScreen(
      enabled: _enabled,
      loadError: _loadError,
      setupSecret: setup?.secret,
      setupUri: setup?.otpauthUri,
      onRetry: _retry,
      onStartSetup: _startSetup,
      onEnable: _enable,
      onDisable: _disable,
      onBack: () => Navigator.of(context).pop(),
    );
  }
}
