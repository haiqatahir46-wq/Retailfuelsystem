import 'package:flutter/material.dart';
import '../models/sales.dart';
import '../models/station.dart';
import '../models/tank_stock.dart';
import '../screens/dashboard_screen.dart';
import '../screens/help_center_screen.dart';
import '../screens/logs_screen.dart';
import '../screens/nozzles_screen.dart';
import '../screens/settings_screen.dart';
import '../screens/stations_screen.dart';
import '../screens/stock_screen.dart';
import '../screens/threshold_screen.dart';
import '../state/app_session.dart';
import '../theme/app_colors.dart';
import '../theme/app_decorations.dart';
import '../theme/tank_health_style.dart';
import '../widgets/app_bottom_nav_bar.dart';
import '../widgets/empty_state.dart';
import '../widgets/tank_widgets.dart';
import 'add_station_route.dart';
import 'login_flow.dart';
import 'profile_flow.dart';
import 'route_guard.dart';
import 'select_station_flow.dart';
import 'server_action.dart';

/// The five bottom-nav tabs (Dashboard / Nozzles / Tanks / Stock / Add
/// Station) for the session's current station. Each tab is a full Scaffold
/// with its own AppBottomNavBar; they all sit in an IndexedStack, so
/// switching tabs only changes which one is visible and each keeps its state
/// (the chosen Dashboard period, the scroll position). Each tab's key
/// includes the station id, so switching station starts every tab afresh
/// instead of carrying one station's form or selection into another's.
///
/// Reads the owner, the current station and its data from the session and
/// passes them into the screens. Drill-downs (Profile, Threshold, Reorder,
/// Help Center, Settings, Select Station) are pushed on top of whichever
/// tab is active. System back on any tab but Dashboard goes to Dashboard.
class MainTabsFlow extends StatefulWidget {
  const MainTabsFlow({super.key});

  @override
  State<MainTabsFlow> createState() => _MainTabsFlowState();
}

class _MainTabsFlowState extends State<MainTabsFlow> {
  int _tabIndex = AppTab.dashboard;

  void _goToTab(int i) => setState(() => _tabIndex = i);

  /// Back on a tab other than Dashboard (PopScope's canPop is false there).
  /// An open drawer is a local history entry on this route, which back
  /// would normally close, so close it first; otherwise go to Dashboard,
  /// where the next back leaves as usual.
  void _handleBlockedBack() {
    if (ModalRoute.of(context)?.willHandlePopInternally ?? false) {
      // Navigator.pop ignores PopScope and removes the drawer's entry, not
      // this route.
      Navigator.of(context).pop();
      return;
    }
    _goToTab(AppTab.dashboard);
  }

  void _openHelpCenter() {
    if (!isTopRoute(context)) return;
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (context) => HelpCenterScreen(onBack: () => Navigator.of(context).pop()),
      ),
    );
  }

  void _openSettings() {
    if (!isTopRoute(context)) return;
    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (context) => SettingsScreen(
          onBack: () => Navigator.of(context).pop(),
          onLogout: () => logOut(context),
        ),
      ),
    );
  }

  void _openSelectStation() {
    if (!isTopRoute(context)) return;
    Navigator.of(context).push(
      MaterialPageRoute(builder: (context) => const SelectStationFlow()),
    );
  }

  /// Profile is a push, not a tab - but it has its own bottom nav (see
  /// ProfileScreen's navIndex/onNavTap), so tapping a tab FROM Profile
  /// needs to pop back here and land on that tab rather than pushing a
  /// second copy of the main tabs. Returning the tapped index via pop's
  /// result is what makes that work.
  void _openProfile() async {
    if (!isTopRoute(context)) return;
    final tappedTab = await Navigator.of(context).push<int>(
      MaterialPageRoute(builder: (context) => ProfileFlow(navIndex: _tabIndex)),
    );
    if (tappedTab != null && mounted) setState(() => _tabIndex = tappedTab);
  }

  // Set Threshold on ANY tank card opens the full list of that station's
  // tanks, matching ThresholdScreen's own design; Create Reorder (and
  // Threshold's Reorder button) opens the vehicle log form as its own page.
  // [from] is the context of the route doing the opening (the tabs, or
  // Threshold for its Reorder button), checked so a double tap opens one
  // screen. Each route reads the session in its builder, so a confirmed
  // threshold or a saved log redraws that screen - and the tabs underneath
  // - straight away.

  void _openThreshold(BuildContext from, String stationId) {
    if (!isTopRoute(from)) return;
    Navigator.of(from).push(
      MaterialPageRoute(
        builder: (context) {
          final session = AppSessionScope.of(context);
          return ThresholdScreen(
            stationName: session.stationById(stationId)?.name ?? '',
            tanks: session.tanksFor(stationId),
            onBack: () => Navigator.of(context).pop(),
            // Stays open, so the other tanks can be set too.
            onConfirmThreshold: (tank, litres) async {
              var saved = false;
              await runServerAction(context, () async => saved = await session.setThreshold(tank.id, litres));
              if (saved && context.mounted) {
                _showSnackBar(context, '${tank.fuelName} threshold set to ${formatThousands(litres)} L');
              }
            },
            onReorder: (_) => _openCreateReorder(context, stationId),
          );
        },
      ),
    );
  }

  void _openCreateReorder(BuildContext from, String stationId) {
    if (!isTopRoute(from)) return;
    Navigator.of(from).push(
      MaterialPageRoute(
        builder: (context) {
          final session = AppSessionScope.of(context);
          return LogsScreen(
            stationName: session.stationById(stationId)?.name ?? '',
            entries: session.logsFor(stationId),
            nozzles: session.nozzlesFor(stationId),
            onBack: () => Navigator.of(context).pop(),
            // Same save as the Logs tab: a refusal shows its reason and the
            // form keeps what was typed.
            onSaveLog: (log) async {
              var saved = false;
              await runServerAction(context, () async => saved = await session.addVehicleLog(stationId: stationId, log: log) != null);
              return saved;
            },
          );
        },
      ),
    );
  }

  /// Suspends [station] (one the owner sold), after asking, or makes it
  /// active again. A suspension the session would refuse (a station still
  /// being set up, or the last active one) says why instead of asking.
  /// Suspending the station the tabs show switches them to another.
  Future<void> _setSuspended(Station station, bool suspended) async {
    if (!isTopRoute(context)) return;
    final session = AppSessionScope.read(context);
    if (suspended) {
      final refusal = session.suspendRefusal(station.id);
      if (refusal != null) {
        _showSnackBar(context, refusal);
        return;
      }
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: Text('Suspend ${station.name}?'),
          content: const Text(
            'Do this once the station is sold. It stays in your list with its history, but it '
            "can't be opened, nothing new is recorded for it, and its device and Station ID "
            'sign-in stop working. You can make it active again later.',
          ),
          actions: [
            TextButton(onPressed: () => Navigator.of(dialogContext).pop(false), child: const Text('Cancel')),
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(true),
              style: TextButton.styleFrom(foregroundColor: AppColors.statusFault),
              child: const Text('Suspend'),
            ),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
    }
    final done = await runServerAction(context, () => session.setStationSuspended(station.id, suspended: suspended));
    if (done && mounted) {
      _showSnackBar(context, suspended ? '${station.name} suspended' : '${station.name} is active again');
    }
  }

  static void _showSnackBar(BuildContext context, String message) {
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(message)));
  }

  @override
  Widget build(BuildContext context) {
    final session = AppSessionScope.of(context);
    final owner = session.owner;
    final station = session.currentStation;
    // Signed out while this route is on its way out (logOut clears the
    // session before Login replaces it): nothing left to show.
    if (owner == null || station == null) return const ColoredBox(color: AppColors.background);

    final id = station.id;
    // With the server, a station's data arrives after it is picked; until
    // it has, show that it's loading (or why it couldn't load).
    if (!session.hasDataFor(id)) {
      return _StationLoading(
        stationName: station.name,
        error: session.isLoading(id) ? null : session.loadErrorFor(id),
        onRetry: session.refresh,
        onLogout: () => logOut(context),
      );
    }
    final tanks = session.tanksFor(id);
    final nozzles = session.nozzlesFor(id);
    List<PeriodSales> salesFor(SalesReportPeriod period) => session.salesFor(id, period);
    // The drawer's second line: the owner's email, or which station signed
    // in (a station sign-in isn't given the owner's email).
    final accountLine = session.isStationSignIn ? 'Station ID ${station.id}' : owner.email;

    final tabs = <Widget>[
      DashboardScreen(
        key: ValueKey('dashboard-$id'),
        stationId: id,
        stationName: station.name,
        userName: owner.name,
        userEmail: accountLine,
        tanks: tanks,
        nozzles: nozzles,
        salesFor: salesFor,
        forecast: session.forecastFor(id),
        onNavTap: _goToTab,
        onProfileTap: _openProfile,
        onHelpCenterTap: _openHelpCenter,
        onSettingsTap: _openSettings,
        onLogoutTap: () => logOut(context),
        onLocationTap: _openSelectStation,
      ),
      NozzlesScreen(
        key: ValueKey('nozzles-$id'),
        stationId: id,
        stationName: station.name,
        nozzles: nozzles,
        salesFor: salesFor,
        onNavTap: _goToTab,
        onProfileTap: _openProfile,
      ),
      _TanksTab(
        key: ValueKey('tanks-$id'),
        stationName: station.name,
        tanks: tanks,
        onNavTap: _goToTab,
      ),
      StockScreen(
        key: ValueKey('stock-$id'),
        stationName: station.name,
        userName: owner.name,
        userEmail: accountLine,
        tanks: tanks,
        purchaseOrders: session.purchaseOrdersFor(id),
        onNavTap: _goToTab,
        onStationTap: _openSelectStation,
        onSetThreshold: (_) => _openThreshold(context, id),
        onCreateReorder: (_) => _openCreateReorder(context, id),
        onProfileTap: _openProfile,
        onHelpCenterTap: _openHelpCenter,
        onSettingsTap: _openSettings,
        onLogoutTap: () => logOut(context),
      ),
      StationsScreen(
        key: ValueKey('stations-$id'),
        stationName: station.name,
        stations: session.stations,
        currentStationId: id,
        onNavTap: _goToTab,
        // Adding, suspending and reactivating are the owner's (the server
        // refuses them to a Station ID sign-in too).
        onAddStation: session.isStationSignIn ? null : () => openAddStation(context),
        onSetSuspended: session.isStationSignIn ? null : _setSuspended,
        notice: session.isStationSignIn
            ? "Only the owner can add or suspend stations. Sign in with the owner's email and password."
            : null,
      ),
    ];

    return PopScope(
      canPop: _tabIndex == AppTab.dashboard,
      onPopInvokedWithResult: (didPop, result) {
        if (!didPop) _handleBlockedBack();
      },
      child: IndexedStack(
        index: _tabIndex,
        sizing: StackFit.expand,
        children: [
          // Every tab's Scaffold shows the app's SnackBars, and each
          // SnackBar carries a Hero. Only the visible tab's heroes may join
          // a route transition, or Flutter finds several with one tag.
          for (var i = 0; i < tabs.length; i++) HeroMode(enabled: i == _tabIndex, child: tabs[i]),
        ],
      ),
    );
  }
}

/// Tanks tab - a quick-glance read of every tank's fill level and health,
/// from the same session.tanksFor list Stock shows, so the numbers never
/// drift apart, but without Stock's management actions (Set Threshold/
/// Create Reorder/purchase orders) - those stay on Stock, this is just the
/// at-a-glance view the bottom nav's separate "Tanks" icon implies.
/// Private to this file - nothing outside MainTabsFlow ever needs to build
/// one directly.
class _TanksTab extends StatelessWidget {
  final String stationName;
  final List<TankStock> tanks;
  final ValueChanged<int> onNavTap;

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
        bottom: const PreferredSize(
          preferredSize: Size.fromHeight(1),
          child: Divider(height: 1, color: AppColors.borderDivider),
        ),
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(20, 16, 20, 20),
        children: [
          const Text(
            'Tank Levels',
            style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: AppColors.primaryText),
          ),
          const SizedBox(height: 14),
          if (tanks.isEmpty) const EmptyState('No tanks set up for this station yet.'),
          for (final tank in tanks) ...[
            _TankLevelCard(tank: tank),
            const SizedBox(height: 12),
          ],
        ],
      ),
      bottomNavigationBar: AppBottomNavBar(currentIndex: AppTab.tanks, onTap: onNavTap),
    );
  }

  const _TanksTab({
    super.key,
    required this.stationName,
    required this.tanks,
    required this.onNavTap,
  });
}

class _TankLevelCard extends StatelessWidget {
  final TankStock tank;

  @override
  Widget build(BuildContext context) {
    final statusColor = tank.health.color;

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: AppDecorations.card,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          TankCardHeader(tank: tank),
          const SizedBox(height: 10),
          ClipRRect(
            borderRadius: BorderRadius.circular(6),
            child: LinearProgressIndicator(
              value: tank.percentFull,
              minHeight: 8,
              backgroundColor: AppColors.background,
              valueColor: AlwaysStoppedAnimation(statusColor),
            ),
          ),
          const SizedBox(height: 6),
          Text(
            '${formatThousands(tank.currentVolume)} L of ${formatThousands(tank.capacity)} L (${(tank.percentFull * 100).round()}%)',
            style: const TextStyle(fontSize: 12, color: AppColors.secondaryText),
          ),
        ],
      ),
    );
  }

  const _TankLevelCard({required this.tank});
}

/// What the main tabs show while the current station's data is on its way
/// from the server, or why it couldn't be loaded ([error]), with Retry and
/// a way out.
class _StationLoading extends StatelessWidget {
  final String stationName;
  final String? error;
  final Future<void> Function() onRetry;
  final VoidCallback onLogout;

  @override
  Widget build(BuildContext context) {
    final failed = error != null;
    return Scaffold(
      backgroundColor: AppColors.background,
      body: SafeArea(
        child: Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (failed)
                  const Icon(Icons.cloud_off_outlined, size: 40, color: AppColors.secondaryText)
                else
                  const CircularProgressIndicator(color: AppColors.brandRed),
                const SizedBox(height: 16),
                Text(
                  failed ? "Couldn't load $stationName" : 'Loading $stationName…',
                  textAlign: TextAlign.center,
                  style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: AppColors.primaryText),
                ),
                if (failed) ...[
                  const SizedBox(height: 8),
                  Text(
                    error!,
                    textAlign: TextAlign.center,
                    style: const TextStyle(fontSize: 13, color: AppColors.secondaryText),
                  ),
                  const SizedBox(height: 20),
                  ElevatedButton(
                    onPressed: onRetry,
                    style: ElevatedButton.styleFrom(
                      backgroundColor: AppColors.brandRed,
                      foregroundColor: Colors.white,
                      minimumSize: const Size(140, 44),
                    ),
                    child: const Text('Retry'),
                  ),
                  TextButton(
                    onPressed: onLogout,
                    style: TextButton.styleFrom(foregroundColor: AppColors.secondaryText),
                    child: const Text('Log Out'),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }

  const _StationLoading({
    required this.stationName,
    required this.error,
    required this.onRetry,
    required this.onLogout,
  });
}
