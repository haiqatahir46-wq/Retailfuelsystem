import 'package:flutter/material.dart';
import '../theme/app_colors.dart';
import '../utils/validators.dart';
import '../widgets/app_text_field.dart';

/// The second step of signing in, for an owner with two-step login on:
/// after the right password, the 6-digit code their authenticator app
/// (such as Google Authenticator) shows for PARCO Fuel System. Verify only
/// goes ahead with 6 digits (Validators.twoStepCode).
class TwoStepCodeScreen extends StatefulWidget {
  final ValueChanged<String> onVerify;
  final VoidCallback? onBack;

  const TwoStepCodeScreen({super.key, required this.onVerify, this.onBack});

  @override
  State<TwoStepCodeScreen> createState() => _TwoStepCodeScreenState();
}

class _TwoStepCodeScreenState extends State<TwoStepCodeScreen> {
  final _codeController = TextEditingController();
  final _formKey = GlobalKey<FormState>();
  var _autovalidate = AutovalidateMode.disabled;

  @override
  void dispose() {
    _codeController.dispose();
    super.dispose();
  }

  void _verify() {
    if (!_formKey.currentState!.validate()) {
      setState(() => _autovalidate = AutovalidateMode.onUserInteraction);
      return;
    }
    widget.onVerify(_codeController.text.trim());
  }

  @override
  Widget build(BuildContext context) {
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
      body: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(24, 28, 24, 24),
        child: Form(
          key: _formKey,
          autovalidateMode: _autovalidate,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Icon(Icons.phonelink_lock_outlined, size: 44, color: AppColors.brandRed),
              const SizedBox(height: 16),
              const Text(
                'Enter the 6-digit code',
                textAlign: TextAlign.center,
                style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700, color: AppColors.primaryText),
              ),
              const SizedBox(height: 8),
              const Text(
                'Open your authenticator app (such as Google Authenticator) and type the code it shows '
                'for PARCO Fuel System.',
                textAlign: TextAlign.center,
                style: TextStyle(fontSize: 13, color: AppColors.secondaryText),
              ),
              const SizedBox(height: 24),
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
              ElevatedButton(
                onPressed: _verify,
                style: ElevatedButton.styleFrom(
                  minimumSize: const Size.fromHeight(52),
                  backgroundColor: AppColors.brandRed,
                  foregroundColor: Colors.white,
                  elevation: 0,
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                  textStyle: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
                ),
                child: const Text('Verify'),
              ),
              const SizedBox(height: 20),
              const Text(
                'Lost your phone? Ask whoever runs the PARCO server to turn two-step login off for your account.',
                textAlign: TextAlign.center,
                style: TextStyle(fontSize: 12, color: AppColors.secondaryText),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
