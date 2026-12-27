import 'package:flutter/material.dart';
import '../theme/app_colors.dart';
import '../utils/validators.dart';
import '../widgets/app_text_field.dart';

/// What the owner chose in [ServerAddressDialog]: a new [address], or null
/// to go back to the app's default server.
class ServerAddressChoice {
  final String? address;

  const ServerAddressChoice(this.address);
}

/// Opened from the login screen's "Server address" link. Asks for the
/// address of the PARCO server, such as the https:// address its secure
/// tunnel shows (start_tunnel.bat), so an owner in another country can sign
/// in. Save only goes ahead with a valid address (Validators.serverAddress).
///
/// Pops a [ServerAddressChoice] on Save or "Use default" (offered when
/// [isCustom], i.e. an address was typed before), and null on Cancel.
class ServerAddressDialog extends StatefulWidget {
  final String current;
  final bool isCustom;

  const ServerAddressDialog({super.key, required this.current, required this.isCustom});

  @override
  State<ServerAddressDialog> createState() => _ServerAddressDialogState();
}

class _ServerAddressDialogState extends State<ServerAddressDialog> {
  late final _controller = TextEditingController(text: widget.isCustom ? widget.current : '');
  final _formKey = GlobalKey<FormState>();
  var _autovalidate = AutovalidateMode.disabled;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _save() {
    if (!_formKey.currentState!.validate()) {
      setState(() => _autovalidate = AutovalidateMode.onUserInteraction);
      return;
    }
    Navigator.of(context).pop(ServerAddressChoice(_controller.text.trim()));
  }

  @override
  Widget build(BuildContext context) {
    final buttonStyle = TextButton.styleFrom(
      minimumSize: const Size(48, 48),
      foregroundColor: AppColors.brandRed,
      textStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
    );
    return AlertDialog(
      backgroundColor: AppColors.cardBackground,
      title: const Text(
        'Server address',
        style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: AppColors.primaryText),
      ),
      content: SingleChildScrollView(
        child: Form(
          key: _formKey,
          autovalidateMode: _autovalidate,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text(
                'Signing in from another country? Type the https:// address of your PARCO server. '
                'Ask whoever runs the server for it.',
                style: TextStyle(fontSize: 13, color: AppColors.secondaryText),
              ),
              const SizedBox(height: 16),
              AppTextField(
                key: const ValueKey('server-address-field'),
                label: 'Address',
                hint: 'https://name.trycloudflare.com',
                controller: _controller,
                keyboardType: TextInputType.url,
                textInputAction: TextInputAction.done,
                validator: Validators.serverAddress(),
              ),
              const SizedBox(height: 10),
              Text(
                'Now using: ${widget.current}',
                style: const TextStyle(fontSize: 12, color: AppColors.secondaryText),
              ),
            ],
          ),
        ),
      ),
      actionsOverflowButtonSpacing: 4,
      actions: [
        if (widget.isCustom)
          TextButton(
            style: buttonStyle,
            onPressed: () => Navigator.of(context).pop(const ServerAddressChoice(null)),
            child: const Text('Use default'),
          ),
        TextButton(
          style: buttonStyle,
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('Cancel'),
        ),
        TextButton(
          style: buttonStyle,
          onPressed: _save,
          child: const Text('Save'),
        ),
      ],
    );
  }
}
