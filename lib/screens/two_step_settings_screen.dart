import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:qr_flutter/qr_flutter.dart';
import '../theme/app_colors.dart';
import '../utils/validators.dart';
import '../widgets/app_text_field.dart';

/// Profile -> Two-step login, for an owner (a station sign-in doesn't see
/// it). With two-step login on, signing in needs the password and then the
/// 6-digit code from an authenticator app on the owner's phone, so a stolen
/// password alone can't open their stations, from anywhere in the world.
///
/// What it shows comes from TwoStepSettingsFlow:
/// - [enabled] null: loading, or [loadError] with Retry ([onRetry]).
/// - off: what two-step login is, and "Turn on" ([onStartSetup]). Once the
///   server sends [setupSecret] and [setupUri]: a QR code to scan, the key
///   to type or copy instead (an authenticator on this same phone can't
///   scan its own screen), and a code to confirm it ([onEnable]).
/// - on: turning it off takes the password and a code ([onDisable]).
class TwoStepSettingsScreen extends StatefulWidget {
  final bool? enabled;
  final String? loadError;
  final String? setupSecret;
  final String? setupUri;
  final VoidCallback? onRetry;
  final VoidCallback? onStartSetup;
  final ValueChanged<String>? onEnable;
  final void Function(String password, String code)? onDisable;
  final VoidCallback? onBack;

  const TwoStepSettingsScreen({
    super.key,
    required this.enabled,
    this.loadError,
    this.setupSecret,
    this.setupUri,
    this.onRetry,
    this.onStartSetup,
    this.onEnable,
    this.onDisable,
    this.onBack,
  });

  @override
  State<TwoStepSettingsScreen> createState() => _TwoStepSettingsScreenState();
}

class _TwoStepSettingsScreenState extends State<TwoStepSettingsScreen> {
  final _codeController = TextEditingController();
  final _passwordController = TextEditingController();
  final _formKey = GlobalKey<FormState>();
  var _autovalidate = AutovalidateMode.disabled;
  bool _obscurePassword = true;

  @override
  void didUpdateWidget(TwoStepSettingsScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    // A new step (turned on, turned off, a new key): its form starts empty.
    if (oldWidget.enabled != widget.enabled || oldWidget.setupSecret != widget.setupSecret) {
      _codeController.clear();
      _passwordController.clear();
      _autovalidate = AutovalidateMode.disabled;
    }
  }

  @override
  void dispose() {
    _codeController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  bool _validate() {
    if (_formKey.currentState!.validate()) return true;
    setState(() => _autovalidate = AutovalidateMode.onUserInteraction);
    return false;
  }

  void _enable() {
    if (_validate()) widget.onEnable?.call(_codeController.text.trim());
  }

  void _disable() {
    if (_validate()) widget.onDisable?.call(_passwordController.text, _codeController.text.trim());
  }

  Future<void> _copyKey(String secret) async {
    final messenger = ScaffoldMessenger.maybeOf(context);
    await Clipboard.setData(ClipboardData(text: secret));
    messenger
      ?..hideCurrentSnackBar()
      ..showSnackBar(const SnackBar(content: Text('Key copied. Paste it into your authenticator app.')));
  }

  @override
  Widget build(BuildContext context) {
    final enabled = widget.enabled;
    final secret = widget.setupSecret;
    final uri = widget.setupUri;
    final Widget body;
    if (enabled == null) {
      body = _loadingOrFailed();
    } else if (enabled) {
      body = _onView();
    } else if (secret != null && uri != null) {
      body = _setupView(secret, uri);
    } else {
      body = _offView();
    }
    return Scaffold(
      backgroundColor: AppColors.background,
      appBar: AppBar(
        backgroundColor: AppColors.cardBackground,
        elevation: 0,
        foregroundColor: AppColors.primaryText,
        leading: IconButton(
          icon: const Icon(Icons.arrow_back),
          tooltip: MaterialLocalizations.of(context).backButtonTooltip,
          onPressed: widget.onBack,
        ),
        title: const Text(
          'Two-step login',
          style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: AppColors.primaryText),
        ),
        bottom: const PreferredSize(
          preferredSize: Size.fromHeight(1),
          child: Divider(height: 1, color: AppColors.borderDivider),
        ),
      ),
      body: body,
    );
  }

  Widget _loadingOrFailed() {
    final error = widget.loadError;
    if (error == null) return const Center(child: CircularProgressIndicator());
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              error,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 14, color: AppColors.secondaryText),
            ),
            const SizedBox(height: 16),
            _OutlinedAction(label: 'Retry', icon: Icons.refresh, onPressed: widget.onRetry),
          ],
        ),
      ),
    );
  }

  Widget _offView() {
    return ListView(
      padding: const EdgeInsets.fromLTRB(24, 24, 24, 24),
      children: [
        const _Status(on: false),
        const SizedBox(height: 16),
        const _Paragraph(
          'With two-step login on, signing in needs your password and then a 6-digit code from an '
          'authenticator app on your phone. Someone who learns your password still can\'t open your '
          'stations, from any country.',
        ),
        const SizedBox(height: 24),
        _FilledAction(label: 'Turn on two-step login', onPressed: widget.onStartSetup),
      ],
    );
  }

  Widget _setupView(String secret, String uri) {
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(24, 24, 24, 24),
      child: Form(
        key: _formKey,
        autovalidateMode: _autovalidate,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const _Step(number: 1, text: 'Install an authenticator app on your phone, such as Google Authenticator.'),
            const SizedBox(height: 14),
            const _Step(
              number: 2,
              text: 'In the app, add an account: scan this QR code, or choose "Enter a setup key" and type '
                  'or paste the key below.',
            ),
            const SizedBox(height: 14),
            Center(
              child: QrImageView(
                data: uri,
                size: 200,
                backgroundColor: Colors.white,
                padding: const EdgeInsets.all(12),
                semanticsLabel: 'QR code for your authenticator app',
              ),
            ),
            const SizedBox(height: 14),
            const Text(
              'Key',
              style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: AppColors.secondaryText),
            ),
            const SizedBox(height: 6),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
              decoration: BoxDecoration(
                color: AppColors.cardBackground,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: AppColors.borderDivider),
              ),
              child: SelectableText(
                _grouped(secret),
                style: const TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 1,
                  color: AppColors.primaryText,
                  fontFamily: 'monospace',
                ),
              ),
            ),
            const SizedBox(height: 10),
            _OutlinedAction(label: 'Copy key', icon: Icons.copy_outlined, onPressed: () => _copyKey(secret)),
            const SizedBox(height: 20),
            const _Step(number: 3, text: 'Type the 6-digit code the app now shows for PARCO Fuel System.'),
            const SizedBox(height: 12),
            AppTextField(
              key: const ValueKey('two-step-code-field'),
              label: 'Code',
              hint: '123456',
              controller: _codeController,
              keyboardType: TextInputType.number,
              textInputAction: TextInputAction.done,
              validator: Validators.twoStepCode(),
            ),
            const SizedBox(height: 24),
            _FilledAction(label: 'Turn on', onPressed: _enable),
          ],
        ),
      ),
    );
  }

  Widget _onView() {
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(24, 24, 24, 24),
      child: Form(
        key: _formKey,
        autovalidateMode: _autovalidate,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const _Status(on: true),
            const SizedBox(height: 16),
            const _Paragraph(
              'Each time you sign in, you\'ll type a code from your authenticator app after your password.',
            ),
            const SizedBox(height: 24),
            const Text(
              'Turn it off',
              style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: AppColors.primaryText),
            ),
            const SizedBox(height: 6),
            const _Paragraph('Type your password and a code from your authenticator app.'),
            const SizedBox(height: 14),
            AppTextField(
              key: const ValueKey('two-step-password-field'),
              label: 'Password',
              hint: 'Enter your password',
              controller: _passwordController,
              obscureText: _obscurePassword,
              textInputAction: TextInputAction.next,
              validator: Validators.requiredText('Enter your password'),
              suffixIcon: IconButton(
                tooltip: _obscurePassword ? 'Show password' : 'Hide password',
                icon: Icon(
                  _obscurePassword ? Icons.visibility_off_outlined : Icons.visibility_outlined,
                  color: AppColors.secondaryText,
                  size: 20,
                ),
                onPressed: () => setState(() => _obscurePassword = !_obscurePassword),
              ),
            ),
            const SizedBox(height: 14),
            AppTextField(
              key: const ValueKey('two-step-code-field'),
              label: 'Code',
              hint: '123456',
              controller: _codeController,
              keyboardType: TextInputType.number,
              textInputAction: TextInputAction.done,
              validator: Validators.twoStepCode(),
            ),
            const SizedBox(height: 24),
            OutlinedButton(
              onPressed: _disable,
              style: OutlinedButton.styleFrom(
                minimumSize: const Size.fromHeight(48),
                foregroundColor: AppColors.statusFault,
                side: const BorderSide(color: AppColors.statusFault, width: 1.5),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                textStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
              ),
              child: const Text('Turn off two-step login'),
            ),
          ],
        ),
      ),
    );
  }

  /// "ABCDEFGH..." as "ABCD EFGH ...", easier to read and type.
  static String _grouped(String secret) {
    final groups = <String>[];
    for (var i = 0; i < secret.length; i += 4) {
      groups.add(secret.substring(i, i + 4 > secret.length ? secret.length : i + 4));
    }
    return groups.join(' ');
  }
}

class _Status extends StatelessWidget {
  final bool on;

  const _Status({required this.on});

  @override
  Widget build(BuildContext context) {
    final color = on ? AppColors.statusDispensing : AppColors.secondaryText;
    return Row(
      children: [
        Icon(on ? Icons.verified_user : Icons.shield_outlined, size: 28, color: color),
        const SizedBox(width: 12),
        Expanded(
          child: Text(
            on ? 'Two-step login is on' : 'Two-step login is off',
            style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: AppColors.primaryText),
          ),
        ),
      ],
    );
  }
}

class _Paragraph extends StatelessWidget {
  final String text;

  const _Paragraph(this.text);

  @override
  Widget build(BuildContext context) {
    return Text(text, style: const TextStyle(fontSize: 13.5, height: 1.4, color: AppColors.secondaryText));
  }
}

class _Step extends StatelessWidget {
  final int number;
  final String text;

  const _Step({required this.number, required this.text});

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: 24,
          height: 24,
          alignment: Alignment.center,
          decoration: const BoxDecoration(color: AppColors.redLightSelected, shape: BoxShape.circle),
          child: Text(
            '$number',
            style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: AppColors.brandRed),
          ),
        ),
        const SizedBox(width: 12),
        Expanded(
          child: Text(
            text,
            style: const TextStyle(fontSize: 13.5, height: 1.4, color: AppColors.primaryText),
          ),
        ),
      ],
    );
  }
}

class _FilledAction extends StatelessWidget {
  final String label;
  final VoidCallback? onPressed;

  const _FilledAction({required this.label, required this.onPressed});

  @override
  Widget build(BuildContext context) {
    return ElevatedButton(
      onPressed: onPressed,
      style: ElevatedButton.styleFrom(
        minimumSize: const Size.fromHeight(50),
        backgroundColor: AppColors.brandRed,
        foregroundColor: Colors.white,
        elevation: 0,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
        textStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
      ),
      child: Text(label),
    );
  }
}

class _OutlinedAction extends StatelessWidget {
  final String label;
  final IconData icon;
  final VoidCallback? onPressed;

  const _OutlinedAction({required this.label, required this.icon, required this.onPressed});

  @override
  Widget build(BuildContext context) {
    return OutlinedButton.icon(
      onPressed: onPressed,
      icon: Icon(icon, size: 18),
      label: Text(label),
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(48, 48),
        foregroundColor: AppColors.brandRed,
        side: const BorderSide(color: AppColors.brandRed, width: 1.5),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
        textStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
      ),
    );
  }
}
