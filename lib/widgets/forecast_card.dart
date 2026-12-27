import 'package:flutter/material.dart';

import '../models/forecast.dart';
import '../models/sales.dart';
import '../theme/app_colors.dart';
import '../theme/app_decorations.dart';

/// The Dashboard's sales forecast (its Today view): what the server's
/// neural network expects each grade to sell over the next 7 days, when
/// each tank would fall below its reorder threshold if no fuel came, and
/// how well the network did on past days it never learned from, next to
/// two simple rules ("same day last week" and the last 28 days' average).
class ForecastCard extends StatelessWidget {
  final SalesForecast forecast;

  const ForecastCard({super.key, required this.forecast});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 14),
      decoration: BoxDecoration(
        color: AppColors.cardBackground,
        borderRadius: BorderRadius.circular(14),
        boxShadow: AppDecorations.cardShadow,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(Icons.insights, size: 18, color: AppColors.brandRed),
              const SizedBox(width: 8),
              Expanded(
                child: Semantics(
                  header: true,
                  child: const Text(
                    'Next 7 Days (AI Forecast)',
                    style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: AppColors.primaryText),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          if (!forecast.available)
            Text(forecast.reason ?? 'No forecast yet.', style: _note)
          else ...[
            for (final grade in forecast.grades) _GradeLine(grade: grade, days: forecast.days.length),
            if (forecast.tanks.isNotEmpty) ...[
              const Divider(height: 18, color: AppColors.borderDivider),
              for (final (i, tank) in forecast.tanks.indexed)
                _TankLine(text: tankOutlookText(tank, _tankName(i), forecast.days), tank: tank),
            ],
            const Divider(height: 18, color: AppColors.borderDivider),
            Text(modelSummary(forecast.model), style: _note),
          ],
        ],
      ),
    );
  }

  /// "Petrol tank", or "Petrol tank 2" when the station has two of a grade.
  String _tankName(int index) {
    final tanks = forecast.tanks;
    final fuel = tanks[index].fuelName;
    final same = [for (final t in tanks) if (t.fuelName == fuel) t];
    if (same.length < 2) return '$fuel tank';
    return '$fuel tank ${same.indexOf(tanks[index]) + 1}';
  }
}

const _note = TextStyle(fontSize: 11.5, height: 1.35, color: AppColors.secondaryText);
const _weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

/// "3.6%" for 0.036.
String formatShare(double share) => '${(share * 100).toStringAsFixed(1)}%';

/// One tank's line, e.g. "Petrol tank: below its threshold on Tue 29 Dec
/// 2026, if no fuel comes". [days] are the forecast's, today (the
/// server's) first.
String tankOutlookText(TankOutlook tank, String name, List<DateTime> days) {
  if (tank.alreadyBelow) return '$name: below its threshold now';
  if (!tank.known) return '$name: no forecast for ${tank.fuelName} yet';
  final on = tank.belowOn;
  if (on == null) return '$name: stays above its threshold all ${days.length} days';
  final when = days.isNotEmpty && on == days.first
      ? 'today'
      : days.length > 1 && on == days[1]
          ? 'tomorrow'
          : 'on ${_weekdays[on.weekday - 1]} ${formatDate(on)}';
  return '$name: below its threshold $when, if no fuel comes';
}

/// How the network did on the test days, next to the two simple rules.
String modelSummary(ForecastModelInfo? model) {
  final error = model?.testError;
  if (model == null || error == null) {
    return 'Made by a neural network that learns from past sales. It is checked once a station has 91 days of sales.';
  }
  final verdict = error.networkIsBest ? 'better than both simple rules' : 'not better than both simple rules yet';
  return 'Neural network (${model.parameters} weights, trained ${formatDate(model.trainedFor)}). '
      'On past days it never saw, it was off by ${formatShare(error.network)}: $verdict '
      '(same day last week ${formatShare(error.lastWeek)}, 28-day average ${formatShare(error.average)}).';
}

class _GradeLine extends StatelessWidget {
  final GradeForecast grade;
  final int days;

  const _GradeLine({required this.grade, required this.days});

  @override
  Widget build(BuildContext context) {
    final total = grade.total;
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.only(top: 5),
            child: Container(
              width: 8,
              height: 8,
              decoration: BoxDecoration(color: AppColors.fuel(grade.fuelName), shape: BoxShape.circle),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  grade.fuelName,
                  style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: AppColors.primaryText),
                ),
                Text(
                  total == null || days == 0
                      ? grade.reason ?? 'No forecast yet.'
                      : 'About ${formatThousands(total / days)} L a day',
                  style: _note,
                ),
              ],
            ),
          ),
          if (total != null) ...[
            const SizedBox(width: 8),
            Text(
              '${formatThousands(total)} L',
              style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: AppColors.primaryText),
            ),
          ],
        ],
      ),
    );
  }
}

class _TankLine extends StatelessWidget {
  final String text;
  final TankOutlook tank;

  const _TankLine({required this.text, required this.tank});

  @override
  Widget build(BuildContext context) {
    final soon = tank.alreadyBelow || tank.belowOn != null;
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(
            soon ? Icons.warning_amber_rounded : Icons.check_circle_outline,
            size: 16,
            color: !tank.known && !tank.alreadyBelow
                ? AppColors.statusIdle
                : soon
                    ? AppColors.statusAttention
                    : AppColors.statusDispensing,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              text,
              style: const TextStyle(fontSize: 12, height: 1.3, color: AppColors.primaryText),
            ),
          ),
        ],
      ),
    );
  }
}
