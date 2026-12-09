import 'package:flutter/material.dart';
import '../theme/app_colors.dart';
import '../widgets/app_bottom_nav_bar.dart';

/// Station profile screen - opened from the profile avatar at the top of
/// the Dashboard and Nozzles tabs, or the drawer's Profile entry. Matches the Figma reference (avatar + stat row,
/// owner name/address, Edit Profile, Account Details/Staff Management/
/// Help & Support, Log Out) with ONE deliberate change: the "Staff" stat
/// is dropped from the quick stats row - staff headcount doesn't belong
/// as a summary number here, it gets its own full screen instead (see
/// StaffManagementScreen).
///
/// Its bottom nav shows [navIndex], the tab Profile was opened from, and
/// reports a tap through [onNavTap] (ProfileFlow pops back to that tab), so
/// it keeps no selected tab of its own (see AppTab).
class ProfileScreen extends StatelessWidget {
  final String stationName;
  final String ownerName;
  final String address;
  final int nozzleCount;

  /// How long the owner's account has existed, e.g. (value: 2, unit:
  /// 'Months'); null leaves that figure out.
  final ({int value, String unit})? accountAge;
  final Widget? profileImage;
  final int navIndex;
  final ValueChanged<int>? onNavTap;
  final VoidCallback? onBack;
  final VoidCallback? onEditProfile;
  final VoidCallback? onAccountDetailsTap;
  final VoidCallback? onStaffManagementTap;

  /// Null hides the "Two-step login" row: a station sign-in, and the demo
  /// data, have no owner's sign-in to protect.
  final VoidCallback? onTwoStepTap;
  final VoidCallback? onHelpSupportTap;
  final VoidCallback? onLogout;

  const ProfileScreen({
    super.key,
    required this.stationName,
    required this.ownerName,
    required this.address,
    required this.nozzleCount,
    this.accountAge,
    this.profileImage,
    this.navIndex = 0,
    this.onNavTap,
    this.onBack,
    this.onEditProfile,
    this.onAccountDetailsTap,
    this.onStaffManagementTap,
    this.onTwoStepTap,
    this.onHelpSupportTap,
    this.onLogout,
  });

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.background,
      appBar: AppBar(
        backgroundColor: AppColors.cardBackground,
        elevation: 0,
        foregroundColor: AppColors.primaryText,
        title: Text(
          stationName,
          style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: AppColors.primaryText),
        ),
        leading: IconButton(
          icon: const Icon(Icons.arrow_back),
          tooltip: MaterialLocalizations.of(context).backButtonTooltip,
          onPressed: onBack,
        ),
        bottom: const PreferredSize(
          preferredSize: Size.fromHeight(1),
          child: Divider(height: 1, color: AppColors.borderDivider),
        ),
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(24, 24, 24, 24),
        children: [
          // Avatar + stat row, side by side - matches the Figma reference's
          // layout (picture on the left, stat columns to its right on the
          // same line), just without the "Staff" column.
          Row(
            children: [
              CircleAvatar(
                radius: 32,
                backgroundColor: AppColors.redLightSelected,
                child: profileImage ?? const Icon(Icons.person, size: 32, color: AppColors.brandRed),
              ),
              const SizedBox(width: 24),
              _ProfileStat(value: '$nozzleCount', label: 'Nozzles'),
              if (accountAge case final age?) ...[
                const SizedBox(width: 32),
                _ProfileStat(value: '${age.value}', label: age.unit),
              ],
            ],
          ),
          const SizedBox(height: 20),
          Text(
            ownerName,
            style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: AppColors.primaryText),
          ),
          const SizedBox(height: 4),
          Text(address, style: const TextStyle(fontSize: 13, color: AppColors.secondaryText)),
          // Edit Profile and Account Details are hidden until they have
          // somewhere to save to (null handlers), rather than shown dead.
          if (onEditProfile != null) ...[
            const SizedBox(height: 20),
            ElevatedButton.icon(
              onPressed: onEditProfile,
              icon: const Icon(Icons.edit_outlined, size: 18),
              label: const Text('Edit Profile'),
              style: ElevatedButton.styleFrom(
                minimumSize: const Size.fromHeight(48),
                backgroundColor: AppColors.brandRed,
                foregroundColor: Colors.white,
                elevation: 0,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                textStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
              ),
            ),
          ],
          const SizedBox(height: 24),
          if (onAccountDetailsTap != null)
            _ProfileListRow(icon: Icons.badge_outlined, label: 'Account Details', onTap: onAccountDetailsTap),
          // Hidden without a handler: a station sign-in has no staff list.
          if (onStaffManagementTap != null)
            _ProfileListRow(icon: Icons.groups_outlined, label: 'Staff Management', onTap: onStaffManagementTap),
          if (onTwoStepTap != null)
            _ProfileListRow(icon: Icons.phonelink_lock_outlined, label: 'Two-step login', onTap: onTwoStepTap),
          _ProfileListRow(icon: Icons.help_outline, label: 'Help & Support', onTap: onHelpSupportTap),
          const SizedBox(height: 28),
          OutlinedButton.icon(
            onPressed: onLogout,
            icon: const Icon(Icons.logout, size: 18),
            label: const Text('Log Out'),
            style: OutlinedButton.styleFrom(
              minimumSize: const Size.fromHeight(48),
              foregroundColor: AppColors.statusFault,
              side: const BorderSide(color: AppColors.statusFault, width: 1.5),
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
              textStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
            ),
          ),
        ],
      ),
      bottomNavigationBar: AppBottomNavBar(currentIndex: navIndex, onTap: (i) => onNavTap?.call(i)),
    );
  }
}

class _ProfileStat extends StatelessWidget {
  final String value;
  final String label;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          value,
          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: AppColors.primaryText),
        ),
        const SizedBox(height: 2),
        Text(label, style: const TextStyle(fontSize: 11, color: AppColors.secondaryText)),
      ],
    );
  }

  const _ProfileStat({required this.value, required this.label});
}

class _ProfileListRow extends StatelessWidget {
  final IconData icon;
  final String label;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 14),
        decoration: const BoxDecoration(
          border: Border(bottom: BorderSide(color: AppColors.borderDivider)),
        ),
        child: Row(
          children: [
            Icon(icon, size: 20, color: AppColors.brandRed),
            const SizedBox(width: 14),
            Expanded(
              child: Text(
                label,
                style: const TextStyle(fontSize: 14.5, fontWeight: FontWeight.w600, color: AppColors.primaryText),
              ),
            ),
            const Icon(Icons.arrow_forward_ios, size: 14, color: AppColors.secondaryText),
          ],
        ),
      ),
    );
  }

  const _ProfileListRow({required this.icon, required this.label, this.onTap});
}
