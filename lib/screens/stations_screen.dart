import 'package:flutter/material.dart';
import '../models/station.dart';
import '../theme/app_colors.dart';
import '../widgets/app_bottom_nav_bar.dart';

/// The "Add Station" tab: the owner's stations, each with its status and a
/// Suspend button (for one they've sold) or Reactivate (for a suspended
/// one), and "+ Add Station" below, which opens the Add New Station form.
/// A station still being set up has neither button.
///
/// [onAddStation] and [onSetSuspended] are the owner's: null hides them
/// (a Station ID sign-in), and [notice] then says why.
class StationsScreen extends StatelessWidget {
  final String stationName;
  final List<Station> stations;

  /// The station the other tabs are showing, marked "Currently open".
  final String currentStationId;
  final ValueChanged<int> onNavTap;
  final VoidCallback? onAddStation;

  /// Suspend ([suspended] true) or reactivate [station].
  final void Function(Station station, bool suspended)? onSetSuspended;
  final String? notice;

  @override
  Widget build(BuildContext context) {
    final onAdd = onAddStation;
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
        padding: const EdgeInsets.fromLTRB(20, 16, 20, 24),
        children: [
          Text(
            'Your Stations (${stations.length})',
            style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: AppColors.primaryText),
          ),
          if (notice != null) ...[
            const SizedBox(height: 8),
            Text(notice!, style: const TextStyle(fontSize: 13, color: AppColors.secondaryText)),
          ],
          const SizedBox(height: 14),
          for (final station in stations)
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: _StationCard(
                station: station,
                isCurrent: station.id == currentStationId,
                onSetSuspended: onSetSuspended == null ? null : (suspended) => onSetSuspended!(station, suspended),
              ),
            ),
          if (onAdd != null) ...[
            const SizedBox(height: 6),
            ElevatedButton(
              onPressed: onAdd,
              style: ElevatedButton.styleFrom(
                minimumSize: const Size.fromHeight(52),
                backgroundColor: AppColors.brandRed,
                foregroundColor: Colors.white,
                elevation: 0,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
              ),
              child: const Text(
                '+ Add Station',
                style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, letterSpacing: 0.3),
              ),
            ),
          ],
        ],
      ),
      bottomNavigationBar: AppBottomNavBar(currentIndex: AppTab.addStation, onTap: onNavTap),
    );
  }

  const StationsScreen({
    super.key,
    required this.stationName,
    required this.stations,
    required this.currentStationId,
    required this.onNavTap,
    this.onAddStation,
    this.onSetSuspended,
    this.notice,
  });
}

class _StationCard extends StatelessWidget {
  final Station station;
  final bool isCurrent;
  final ValueChanged<bool>? onSetSuspended;

  @override
  Widget build(BuildContext context) {
    final (statusLabel, statusColor, icon) = switch (station.status) {
      StationStatus.active => ('Active', AppColors.statusDispensing, Icons.local_gas_station_outlined),
      StationStatus.pending => ('Setup pending', AppColors.statusAttention, Icons.hourglass_empty),
      StationStatus.suspended => ('Suspended', AppColors.statusFault, Icons.block),
    };
    final details = [
      if (station.location.isNotEmpty) station.location,
      if (isCurrent) 'Currently open',
    ].join(' · ');
    final onSet = onSetSuspended;

    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: AppColors.cardBackground,
        border: Border.all(color: AppColors.borderDivider),
        borderRadius: BorderRadius.circular(14),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Container(
                width: 44,
                height: 44,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: statusColor.withValues(alpha: 0.12),
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Icon(icon, color: statusColor, size: 20),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      station.name,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: AppColors.primaryText),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      statusLabel,
                      style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: statusColor),
                    ),
                    if (details.isNotEmpty)
                      Text(
                        details,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 12, color: AppColors.secondaryText),
                      ),
                  ],
                ),
              ),
            ],
          ),
          // Suspend for an active station, Reactivate for a suspended one;
          // nothing for one still being set up.
          if (onSet != null && station.status != StationStatus.pending) ...[
            const SizedBox(height: 12),
            OutlinedButton(
              onPressed: () => onSet(!station.isSuspended),
              style: OutlinedButton.styleFrom(
                minimumSize: const Size.fromHeight(44),
                foregroundColor: station.isSuspended ? AppColors.statusDispensing : AppColors.statusFault,
                side: BorderSide(
                  color: station.isSuspended ? AppColors.statusDispensing : AppColors.statusFault,
                  width: 1.4,
                ),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
              ),
              child: Text(station.isSuspended ? 'Reactivate' : 'Suspend'),
            ),
          ],
        ],
      ),
    );
  }

  const _StationCard({required this.station, required this.isCurrent, this.onSetSuspended});
}
