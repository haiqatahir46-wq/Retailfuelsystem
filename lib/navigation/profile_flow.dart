import 'package:flutter/material.dart';
import '../screens/help_center_screen.dart';
import '../models/owner.dart';
import '../screens/profile_screen.dart';
import '../state/app_session.dart';
import '../theme/app_colors.dart';
import 'login_flow.dart';
import 'route_guard.dart';
import 'staff_flow.dart';
import 'two_step_settings_flow.dart';

/// Opened from the Dashboard/Nozzles profile avatar or the drawer (on
/// Dashboard and Stock). Shows the
/// signed-in owner and current station from the session, owns the Account
/// Details / Staff / Help & Support drill-downs, and pops its own
/// bottom-nav taps back up to MainTabsFlow rather than pushing a second
/// copy of the main tabs.
class ProfileFlow extends StatelessWidget {
  final int navIndex;

  @override
  Widget build(BuildContext context) {
    final session = AppSessionScope.of(context);
    final owner = session.owner;
    final station = session.currentStation;
    // Signed out while this route is on its way out (logOut clears the
    // session before Login replaces it): nothing left to show.
    if (owner == null || station == null) return const ColoredBox(color: AppColors.background);

    return ProfileScreen(
      stationName: station.name,
      ownerName: owner.name,
      address: station.location.isEmpty ? station.name : station.location,
      nozzleCount: session.nozzlesFor(station.id).length,
      // How long the account has existed, from the day the server recorded
      // it; left out on the demo data, which has no such day.
      accountAge: owner.since == null ? null : accountAge(owner.since!, DateTime.now()),
      navIndex: navIndex,
      onBack: () => Navigator.of(context).pop(),
      onNavTap: (i) => Navigator.of(context).pop(i),
      // Hidden until the server can save an owner's profile: Account
      // Details' Submit would otherwise throw away what was typed.
      // (AccountDetailsScreen is ready for when it can.)
      onEditProfile: null,
      onAccountDetailsTap: null,
      // Staff is the owner's list: hidden from a station sign-in.
      onStaffManagementTap: session.isStationSignIn
          ? null
          : () {
              if (!isTopRoute(context)) return;
              Navigator.of(context).push(
                MaterialPageRoute(builder: (context) => const StaffFlow()),
              );
            },
      // The owner's own sign-in, with the server: hidden from a station
      // sign-in and on demo data.
      onTwoStepTap: session.isStationSignIn || !session.usesServer
          ? null
          : () {
              if (!isTopRoute(context)) return;
              Navigator.of(context).push(
                MaterialPageRoute(builder: (context) => const TwoStepSettingsFlow()),
              );
            },
      onHelpSupportTap: () {
        if (!isTopRoute(context)) return;
        Navigator.of(context).push(
          MaterialPageRoute(
            builder: (context) => HelpCenterScreen(onBack: () => Navigator.of(context).pop()),
          ),
        );
      },
      onLogout: () => logOut(context),
    );
  }

  const ProfileFlow({super.key, required this.navIndex});
}
