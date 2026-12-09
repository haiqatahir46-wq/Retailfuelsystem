import 'package:flutter/material.dart';
import '../theme/app_colors.dart';
import '../utils/validators.dart';
import '../widgets/app_text_field.dart';
import '../widgets/station_photo.dart';
import '../widgets/wave_clipper.dart';

/// Who is signing in: the owner, with their email, or someone at one
/// station, with that station's own ID and password.
enum SignInMode { owner, station }

/// Sign-in screen. Reuses the exact same station-photo + fixed-wave header
/// as [SplashScreen] (same WaveClipper, same white-backdrop fix so there's
/// no gap color), just with a shorter image panel to leave room for the
/// form below. Sign In only goes ahead once both fields are filled in.
///
/// With [onStationSignIn], an Owner / Station ID switch above the fields
/// lets a station sign in with its own ID and password instead of the
/// owner's email; each way has its own form, so switching starts it afresh
/// (what was typed stays).
///
/// With [onServerAddressTap], a "Server address" link at the bottom shows
/// [serverAddress], the server the app signs in to, and lets it be changed
/// (e.g. to the https:// address of the PARCO server's secure tunnel, for
/// an owner in another country).
class LoginScreen extends StatefulWidget {
  final Widget? stationImage;
  final void Function(String email, String password) onSignIn;
  final void Function(String stationId, String password)? onStationSignIn;
  final VoidCallback? onForgotPassword;
  final VoidCallback? onCreateAccount;
  final String? serverAddress;
  final VoidCallback? onServerAddressTap;

  /// Remember me: whether it starts ticked, and where a change is reported.
  /// Null [onRememberMeChanged] hides it (nothing can be kept on demo data).
  final bool rememberMe;
  final ValueChanged<bool>? onRememberMeChanged;

  const LoginScreen({
    super.key,
    required this.onSignIn,
    this.onStationSignIn,
    this.stationImage,
    this.onForgotPassword,
    this.onCreateAccount,
    this.serverAddress,
    this.onServerAddressTap,
    this.rememberMe = false,
    this.onRememberMeChanged,
  });

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _emailController = TextEditingController();
  final _stationIdController = TextEditingController();
  final _passwordController = TextEditingController();

  /// One form per way of signing in, so switching never carries one's
  /// error messages over to the other.
  final _formKeys = {for (final mode in SignInMode.values) mode: GlobalKey<FormState>()};
  var _mode = SignInMode.owner;
  late bool _rememberMe = widget.rememberMe;
  bool _obscurePassword = true;

  /// Off until the first Sign In, then on, so errors only appear once the
  /// owner has tried to sign in and then clear as each field is fixed.
  var _autovalidate = AutovalidateMode.disabled;

  // Image panel height as a fraction of the screen - shorter than the
  // splash screen's 0.6161 so the form has room to breathe.
  static const double _sceneHeightFactor = 0.3541;

  @override
  void dispose() {
    _emailController.dispose();
    _stationIdController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  void _setMode(SignInMode mode) {
    if (mode == _mode) return;
    setState(() {
      _mode = mode;
      _autovalidate = AutovalidateMode.disabled;
    });
  }

  void _signIn() {
    if (!_formKeys[_mode]!.currentState!.validate()) {
      setState(() => _autovalidate = AutovalidateMode.onUserInteraction);
      return;
    }
    final stationSignIn = widget.onStationSignIn;
    if (_mode == SignInMode.station && stationSignIn != null) {
      stationSignIn(_stationIdController.text.trim(), _passwordController.text);
    } else {
      widget.onSignIn(_emailController.text.trim(), _passwordController.text);
    }
  }

  @override
  Widget build(BuildContext context) {
    // Without a station sign-in to offer, it is always the owner's form.
    final mode = widget.onStationSignIn == null ? SignInMode.owner : _mode;
    return Scaffold(
      backgroundColor: AppColors.cardBackground,
      body: Stack(
        children: [
          // --- Station image panel with the same fixed wave edge ---
          Align(
            alignment: Alignment.topCenter,
            child: FractionallySizedBox(
              heightFactor: _sceneHeightFactor,
              widthFactor: 1,
              child: DecoratedBox(
                decoration: const BoxDecoration(color: AppColors.cardBackground),
                child: ClipPath(
                  clipper: const WaveClipper(),
                  child: SizedBox.expand(child: widget.stationImage ?? const StationPhoto()),
                ),
              ),
            ),
          ),

          // --- Sign-in form ---
          Align(
            alignment: Alignment.bottomCenter,
            child: FractionallySizedBox(
              heightFactor: 1 - _sceneHeightFactor,
              widthFactor: 1,
              child: _SignInForm(
                formKey: _formKeys[mode]!,
                autovalidateMode: _autovalidate,
                mode: mode,
                onModeChanged: widget.onStationSignIn == null ? null : _setMode,
                emailController: _emailController,
                stationIdController: _stationIdController,
                passwordController: _passwordController,
                rememberMe: _rememberMe,
                obscurePassword: _obscurePassword,
                onRememberChanged: widget.onRememberMeChanged == null
                    ? null
                    : (v) {
                        setState(() => _rememberMe = v);
                        widget.onRememberMeChanged!(v);
                      },
                onToggleObscure: () => setState(() => _obscurePassword = !_obscurePassword),
                onForgotPassword: widget.onForgotPassword,
                onCreateAccount: widget.onCreateAccount,
                onSignIn: _signIn,
                serverAddress: widget.serverAddress,
                onServerAddressTap: widget.onServerAddressTap,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _SignInForm extends StatelessWidget {
  final GlobalKey<FormState> formKey;
  final AutovalidateMode autovalidateMode;
  final SignInMode mode;

  /// Null hides the Owner / Station ID switch.
  final ValueChanged<SignInMode>? onModeChanged;
  final TextEditingController emailController;
  final TextEditingController stationIdController;
  final TextEditingController passwordController;
  final bool rememberMe;
  final bool obscurePassword;
  final ValueChanged<bool>? onRememberChanged;
  final VoidCallback onToggleObscure;
  final VoidCallback? onForgotPassword;
  final VoidCallback? onCreateAccount;
  final VoidCallback onSignIn;
  final String? serverAddress;
  final VoidCallback? onServerAddressTap;

  const _SignInForm({
    required this.formKey,
    required this.autovalidateMode,
    required this.mode,
    required this.onModeChanged,
    required this.emailController,
    required this.stationIdController,
    required this.passwordController,
    required this.rememberMe,
    required this.obscurePassword,
    required this.onRememberChanged,
    required this.onToggleObscure,
    required this.onForgotPassword,
    required this.onCreateAccount,
    required this.onSignIn,
    required this.serverAddress,
    required this.onServerAddressTap,
  });

  @override
  Widget build(BuildContext context) {
    final station = mode == SignInMode.station;
    final serverAddressTap = onServerAddressTap;
    final address = serverAddress;
    final modeChanged = onModeChanged;
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(28, 28, 28, 32),
      child: Form(
        key: formKey,
        autovalidateMode: autovalidateMode,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Column(
              children: [
                Text(
                  'FUEL OPS',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 20,
                    fontWeight: FontWeight.w800,
                    letterSpacing: 1,
                    color: AppColors.primaryText,
                  ),
                ),
                SizedBox(height: 4),
                Text(
                  'Fuel Management System',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: AppColors.secondaryText),
                ),
              ],
            ),
            const SizedBox(height: 26),
            Column(
              children: [
                const Text(
                  'Sign In',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 23, fontWeight: FontWeight.w700, color: AppColors.primaryText),
                ),
                const SizedBox(height: 6),
                Text(
                  station ? "Use your station's own ID and password" : 'Access your station operations account',
                  textAlign: TextAlign.center,
                  style: const TextStyle(fontSize: 13, color: AppColors.secondaryText),
                ),
              ],
            ),
            if (modeChanged != null) ...[
              const SizedBox(height: 20),
              _SignInModeSwitch(mode: mode, onChanged: modeChanged),
            ],
            const SizedBox(height: 26),
            if (station)
              AppTextField(
                key: const ValueKey('station-id-field'),
                label: 'Station ID',
                controller: stationIdController,
                hint: 'Enter your station ID, e.g. 34',
                keyboardType: TextInputType.number,
                textInputAction: TextInputAction.next,
                validator: Validators.stationId(),
              )
            else
              AppTextField(
                key: const ValueKey('email-field'),
                label: 'Email / Username',
                controller: emailController,
                hint: 'Enter your email or username',
                keyboardType: TextInputType.emailAddress,
                textInputAction: TextInputAction.next,
                validator: Validators.requiredText('Enter your email or username'),
              ),
            const SizedBox(height: 16),
            AppTextField(
              label: 'Password',
              controller: passwordController,
              hint: station ? "Enter the station's password" : 'Enter your password',
              obscureText: obscurePassword,
              textInputAction: TextInputAction.done,
              validator: Validators.requiredText('Enter your password'),
              suffixIcon: IconButton(
                icon: Icon(
                  obscurePassword ? Icons.visibility_off_outlined : Icons.visibility_outlined,
                  color: AppColors.secondaryText,
                  size: 20,
                ),
                onPressed: onToggleObscure,
              ),
            ),
            const SizedBox(height: 4),
            // A Wrap, not a Row: when a narrow screen or large text leaves
            // no room for both, "Forgot Password?" moves to its own line
            // instead of overflowing.
            Wrap(
              alignment: WrapAlignment.spaceBetween,
              crossAxisAlignment: WrapCrossAlignment.center,
              spacing: 12,
              runSpacing: 8,
              children: [
                // Keeps the sign-in on this device (AppSession.keepSignedIn);
                // hidden where there is nothing to keep (the demo data).
                if (onRememberChanged case final changed?)
                  InkWell(
                    onTap: () => changed(!rememberMe),
                    child: ConstrainedBox(
                      // A 48dp-tall tap target, though the box itself is small.
                      constraints: const BoxConstraints(minHeight: 48),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          SizedBox(
                            width: 18,
                            height: 18,
                            child: Checkbox(
                              value: rememberMe,
                              onChanged: (v) => changed(v ?? false),
                              activeColor: AppColors.brandRed,
                              materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                            ),
                          ),
                          const SizedBox(width: 8),
                          const Text(
                            'Remember me',
                            style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: AppColors.secondaryText),
                          ),
                        ],
                      ),
                    ),
                  ),
                // Hidden until there is a password reset to open.
                if (onForgotPassword != null)
                  GestureDetector(
                    onTap: onForgotPassword,
                    child: const Text(
                      'Forgot Password?',
                      style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: AppColors.brandRed),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 26),
            ElevatedButton(
              onPressed: onSignIn,
              style: ElevatedButton.styleFrom(
                minimumSize: const Size.fromHeight(52),
                backgroundColor: AppColors.brandRed,
                foregroundColor: Colors.white,
                elevation: 6,
                shadowColor: AppColors.brandRed.withValues(alpha: 0.4),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
              ),
              child: const Text(
                'Sign In',
                style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, letterSpacing: 0.3),
              ),
            ),
            const SizedBox(height: 20),
            Row(
              children: [
                const Expanded(child: Divider(color: AppColors.borderDivider)),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 12),
                  child: Text(
                    'OR',
                    style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: AppColors.secondaryText),
                  ),
                ),
                const Expanded(child: Divider(color: AppColors.borderDivider)),
              ],
            ),
            const SizedBox(height: 20),
            OutlinedButton(
              onPressed: onCreateAccount,
              style: OutlinedButton.styleFrom(
                minimumSize: const Size.fromHeight(52),
                foregroundColor: AppColors.brandRed,
                side: const BorderSide(color: AppColors.brandRed, width: 1.5),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
              ),
              child: const Text(
                'Create Account',
                style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, letterSpacing: 0.3),
              ),
            ),
            if (serverAddressTap != null) ...[
              const SizedBox(height: 12),
              TextButton.icon(
                key: const ValueKey('server-address-button'),
                onPressed: serverAddressTap,
                icon: const Icon(Icons.dns_outlined, size: 18),
                label: Text(
                  address == null ? 'Server address' : 'Server address: $address',
                  textAlign: TextAlign.center,
                ),
                style: TextButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  foregroundColor: AppColors.secondaryText,
                  textStyle: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Owner / Station ID: which way to sign in. The chosen one is filled
/// brand-red; each half is a 48dp-tall tap target, and a screen reader
/// hears it as two buttons with the chosen one selected.
class _SignInModeSwitch extends StatelessWidget {
  final SignInMode mode;
  final ValueChanged<SignInMode> onChanged;

  const _SignInModeSwitch({required this.mode, required this.onChanged});

  @override
  Widget build(BuildContext context) {
    return SegmentedButton<SignInMode>(
      segments: const [
        ButtonSegment(value: SignInMode.owner, label: Text('Owner'), icon: Icon(Icons.person_outline, size: 18)),
        ButtonSegment(
          value: SignInMode.station,
          label: Text('Station ID'),
          icon: Icon(Icons.local_gas_station_outlined, size: 18),
        ),
      ],
      selected: {mode},
      showSelectedIcon: false,
      onSelectionChanged: (selected) => onChanged(selected.first),
      style: SegmentedButton.styleFrom(
        minimumSize: const Size(0, 48),
        backgroundColor: AppColors.background,
        foregroundColor: AppColors.secondaryText,
        selectedBackgroundColor: AppColors.brandRed,
        selectedForegroundColor: Colors.white,
        side: const BorderSide(color: AppColors.borderDivider),
        textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      ),
    );
  }
}
