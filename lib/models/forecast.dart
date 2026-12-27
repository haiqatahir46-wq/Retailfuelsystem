/// The sales forecast the server's neural network makes for one station
/// (`GET /stations/{id}/forecast`, backend/app/forecast.py): each grade's
/// litres for the next 7 days, today first, and the day each tank would
/// fall below its reorder threshold if no fuel were delivered.
///
/// The server trains one network a day on every station's past sales and
/// checks it on days it never learned from, against two simple rules
/// ([ForecastErrors]).
class SalesForecast {
  /// False when there is no forecast yet; [reason] then says why (e.g. too
  /// little sales history).
  final bool available;
  final String? reason;

  /// The forecast's days, today first.
  final List<DateTime> days;
  final ForecastModelInfo? model;
  final List<GradeForecast> grades;
  final List<TankOutlook> tanks;

  const SalesForecast({required this.days, required this.model, required this.grades, required this.tanks})
      : available = true,
        reason = null;

  const SalesForecast.unavailable(String this.reason)
      : available = false,
        days = const [],
        model = null,
        grades = const [],
        tanks = const [];
}

/// One grade's forecast.
class GradeForecast {
  final String fuelName;

  /// Litres per day, today first; null when there is no forecast for this
  /// grade, and [reason] says why.
  final List<double>? litres;
  final String? reason;

  const GradeForecast({required this.fuelName, this.litres, this.reason});

  bool get ready => litres != null;

  /// All the days together, from [litres] (never stored separately).
  double? get total => litres?.fold<double>(0, (sum, day) => sum + day);
}

/// How the day's network was made and how well it did.
class ForecastModelInfo {
  final DateTime trainedFor;
  final int hiddenNeurons;

  /// Its weights and biases, what it learned (695 for 35 -> 16 -> 7).
  final int parameters;
  final int trainSamples;
  final int testSamples;
  final int epochs;

  /// Null until a station has 91 days of sales, enough to keep some back
  /// for testing.
  final ForecastErrors? testError;

  const ForecastModelInfo({
    required this.trainedFor,
    required this.hiddenNeurons,
    required this.parameters,
    required this.trainSamples,
    required this.testSamples,
    required this.epochs,
    this.testError,
  });
}

/// The share of the litres each forecast got wrong on the test days (0.036
/// is 3.6%; lower is better): the network, "same day last week" and the
/// last 28 days' average.
class ForecastErrors {
  final double network;
  final double lastWeek;
  final double average;

  const ForecastErrors({required this.network, required this.lastWeek, required this.average});

  /// Whether the network beat both simple rules.
  bool get networkIsBest => network < lastWeek && network < average;
}

/// When one tank would fall below its reorder threshold.
class TankOutlook {
  final String tankId;
  final String fuelName;
  final double currentVolume;
  final double threshold;

  /// Below its threshold already.
  final bool alreadyBelow;

  /// The day it would fall below its threshold with no delivery, within
  /// the forecast's days; null when it stays above them (or [known] is false).
  final DateTime? belowOn;

  /// False when its grade has no forecast (and it isn't below already).
  final bool known;

  const TankOutlook({
    required this.tankId,
    required this.fuelName,
    required this.currentVolume,
    required this.threshold,
    required this.alreadyBelow,
    required this.belowOn,
    required this.known,
  });
}
