import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import '../models/delivery_vehicle.dart';
import '../models/forecast.dart';
import '../models/log_entry.dart';
import '../models/nozzle.dart';
import '../models/owner.dart';
import '../models/sales.dart';
import '../models/station.dart';
import '../models/tank_stock.dart';

/// Where the API server listens. Override it with
/// `--dart-define=API_BASE_URL=http://192.168.1.20:8080`, e.g. for a real
/// phone on the same Wi-Fi as the PC running the server. An address typed
/// on the login screen ("Server address") comes before both.
const kApiBaseUrlOverride = String.fromEnvironment('API_BASE_URL');

/// The server on this PC: the Android emulator reaches the PC's localhost
/// at 10.0.2.2; web, Windows and the iOS simulator use localhost itself.
String defaultApiBaseUrl() {
  if (kApiBaseUrlOverride.isNotEmpty) return kApiBaseUrlOverride;
  if (!kIsWeb && defaultTargetPlatform == TargetPlatform.android) return 'http://10.0.2.2:8080';
  return 'http://localhost:8080';
}

/// A request that failed. [message] is always safe to show the user: the
/// server's own error sentence when it sent one, otherwise a fixed one.
class ApiException implements Exception {
  final String message;

  /// The HTTP status, or null when the server couldn't be reached at all.
  final int? status;

  const ApiException(this.message, {this.status});

  @override
  String toString() => message;
}

/// One station as the server sends it, with its tanks' current levels.
class ApiStation {
  final Station station;
  final List<TankStock> tanks;

  /// Litres already on order per tank id.
  final Map<String, double> pendingLitres;

  const ApiStation({required this.station, required this.tanks, required this.pendingLitres});
}

/// A station's tanks plus what each has on order.
class ApiTanks {
  final List<TankStock> tanks;
  final Map<String, double> pendingLitres;

  const ApiTanks(this.tanks, this.pendingLitres);
}

/// What turning two-step login on starts with: the secret the owner's
/// authenticator app learns, as text and as the otpauth:// link its QR code
/// holds.
class TwoStepSetup {
  final String secret;
  final String otpauthUri;

  const TwoStepSetup({required this.secret, required this.otpauthUri});
}

/// Talks to the PARCO Fuel System API over HTTP and turns its JSON into the
/// app's models. Holds the signed-in owner's token (sent as a bearer token
/// with every request) for as long as the app runs.
class ApiClient {
  ApiClient({http.Client? client, String? baseUrl, this.timeout = const Duration(seconds: 15)})
      : _client = client ?? http.Client(),
        _baseUrl = baseUrl ?? defaultApiBaseUrl();

  final http.Client _client;
  String _baseUrl;
  final Duration timeout;
  String? _token;

  /// A correct password waiting for its two-step code (see [loginWithCode]).
  String? _twoStepTicket;

  String get baseUrl => _baseUrl;
  bool get isSignedIn => _token != null;

  /// The signed-in session's token, for Remember me to keep on the device
  /// (see SessionStore); null when no one is signed in.
  String? get sessionToken => _token;

  /// Picks up a session kept on this device by Remember me. [me] then shows
  /// whether the server still knows it.
  void resumeSession(String token) {
    _token = token;
    _twoStepTicket = null;
  }

  /// Drops a kept session that didn't work, without asking the server.
  void forgetSession() => _token = null;

  /// Who this session belongs to, and for a station sign-in, which station.
  Future<({Owner owner, String? stationId})> me() async {
    final json = _map(await _send('GET', '/me'));
    final station = json['stationId'];
    return (owner: _owner(json), stationId: station is String ? station : null);
  }

  /// Whether the owner's password was right and the server now waits for
  /// the code from their authenticator app.
  bool get awaitingTwoStepCode => _twoStepTicket != null;

  /// Points the app at another server, such as the https:// address of the
  /// PARCO server's secure tunnel, or back to the default with null. A
  /// session belongs to one server, so this is for when no one is signed in.
  void useServerAddress(String? address) {
    _baseUrl = address ?? defaultApiBaseUrl();
    _twoStepTicket = null;
  }

  // ---- Account ----------------------------------------------------------------

  /// Signs in with the owner's email and password. Null when the owner has
  /// two-step login on: the session then starts with [loginWithCode].
  Future<Owner?> login({required String email, required String password}) async {
    _twoStepTicket = null;
    final json = _map(await _send('POST', '/auth/login', body: {'email': email, 'password': password}));
    if (json['twoStepRequired'] == true) {
      final ticket = json['ticket'];
      if (ticket is! String || ticket.isEmpty) throw const ApiException(_unexpected);
      _twoStepTicket = ticket;
      return null;
    }
    return _startSession(json);
  }

  /// The second step of signing in: the 6-digit [code] from the owner's
  /// authenticator app. A wrong code throws, and another code can be tried.
  Future<Owner> loginWithCode(String code) async {
    final ticket = _twoStepTicket;
    if (ticket == null) throw const ApiException(_signInAgain);
    final body = await _send('POST', '/auth/login/two-step', body: {'ticket': ticket, 'code': code});
    _twoStepTicket = null;
    return _startSession(body);
  }

  /// Forgets a sign-in that was waiting for its code (the owner went back).
  void cancelTwoStep() => _twoStepTicket = null;

  /// Whether the signed-in owner has two-step login on.
  Future<bool> twoStepEnabled() async => _map(await _send('GET', '/me'))['twoStep'] == true;

  Future<TwoStepSetup> startTwoStepSetup() async {
    final json = _map(await _send('POST', '/auth/two-step/setup'));
    return TwoStepSetup(secret: _string(json['secret']), otpauthUri: _string(json['otpauthUri']));
  }

  /// Turns two-step login on, once [code] shows the phone has the secret.
  Future<void> enableTwoStep(String code) async {
    await _send('POST', '/auth/two-step/enable', body: {'code': code});
  }

  Future<void> disableTwoStep({required String password, required String code}) async {
    await _send('POST', '/auth/two-step/disable', body: {'password': password, 'code': code});
  }

  /// Signs in with a station's own id and password (the one its owner set,
  /// which its device uses too). The server then shows this session that
  /// station only, and refuses the owner-only changes. The owner comes back
  /// without an email: whoever has the station's password needn't see it.
  Future<Owner> stationLogin({required String stationId, required String password}) async {
    final body = await _send('POST', '/auth/station-login', body: {'stationId': stationId, 'password': password});
    return _startSession(body);
  }

  Future<Owner> signUp({
    required String email,
    required String password,
    required String stationName,
    required int stationCount,
  }) async {
    final body = await _send('POST', '/auth/signup', body: {
      'email': email,
      'password': password,
      'stationName': stationName,
      'stationCount': stationCount,
    });
    return _startSession(body);
  }

  Owner _startSession(Object? body) {
    final json = _map(body);
    final token = json['token'];
    if (token is! String || token.isEmpty) throw const ApiException(_unexpected);
    _token = token;
    _twoStepTicket = null;
    return _owner(json['owner']);
  }

  /// Ends the session on the server (best effort: a network failure here
  /// mustn't stop the app signing out) and forgets the token.
  Future<void> logout() async {
    if (_token == null) return;
    try {
      await _send('POST', '/auth/logout');
    } on ApiException {
      // The server forgets unused sessions after a week anyway.
    } finally {
      _token = null;
    }
  }

  // ---- Reads ----------------------------------------------------------------

  Future<List<ApiStation>> stations() async => _list(await _send('GET', '/stations')).map(_station).toList();


  Future<List<PeriodSales>> sales(String stationId, SalesReportPeriod period) async {
    final rows = _list(await _send('GET', '/stations/${_path(stationId)}/sales?period=${period.name}'));
    return [
      for (final row in rows.map(_map))
        PeriodSales(
          label: _string(row['label']),
          petrolL: _number(row['petrolL']),
          dieselL: _number(row['dieselL']),
          octaneL: _number(row['octaneL']),
          // What the sales took, each at the price charged (see PeriodSales).
          petrolRs: _numberOrNull(row['petrolRevenue']),
          dieselRs: _numberOrNull(row['dieselRevenue']),
          octaneRs: _numberOrNull(row['octaneRevenue']),
        ),
    ];
  }

  Future<ApiTanks> tanks(String stationId) async =>
      _tanks(_list(await _send('GET', '/stations/${_path(stationId)}/tanks')));

  Future<List<Nozzle>> nozzles(String stationId) async =>
      _list(await _send('GET', '/stations/${_path(stationId)}/nozzles')).map(_nozzle).toList();

  Future<List<PurchaseOrder>> purchaseOrders(String stationId) async =>
      _list(await _send('GET', '/stations/${_path(stationId)}/purchase-orders')).map(_order).toList();

  Future<List<VehicleLogEntry>> vehicleLogs(String stationId) async =>
      _list(await _send('GET', '/stations/${_path(stationId)}/vehicle-logs')).map(_logEntry).toList();

  /// The station's sales forecast. The first one of a day can take the
  /// server a few seconds: it trains its neural network then.
  Future<SalesForecast> forecast(String stationId) async =>
      _forecast(_map(await _send('GET', '/stations/${_path(stationId)}/forecast')));

  // ---- Changes --------------------------------------------------------------

  Future<ApiStation> addStation({
    required String name,
    required String location,
    required Map<String, int> nozzleCounts,
    required Map<String, double> capacities,
  }) async {
    return _station(await _send('POST', '/stations', body: {
      'name': name,
      'location': location,
      'nozzleCounts': nozzleCounts,
      'capacities': capacities,
    }));
  }

  Future<ApiStation> updateStationLocation(String stationId, String location) async =>
      _station(await _send('PATCH', '/stations/${_path(stationId)}', body: {'location': location}));

  /// Suspends a station its owner sold, or makes it active again. The
  /// server refuses a station still being set up, and the owner's last
  /// station that isn't suspended.
  Future<ApiStation> setStationSuspended(String stationId, {required bool suspended}) async =>
      _station(await _send('PATCH', '/stations/${_path(stationId)}', body: {
        'status': suspended ? 'suspended' : 'active',
      }));

  /// The Logs tab's Save Log. The server checks that the nozzle is the
  /// station's and pumps that fuel, and works out the amount itself.
  Future<VehicleLogEntry> addVehicleLog(String stationId, NewVehicleLog log) async =>
      _logEntry(await _send('POST', '/stations/${_path(stationId)}/vehicle-logs', body: {
        'vehicle': log.vehicle == DeliveryVehicle.self ? 'self' : 'carriage',
        'fuelType': log.fuelType,
        'nozzleId': log.nozzleId,
        'litres': log.litres,
        'status': log.status == LogStatus.pending ? 'pending' : 'completed',
      }));

  Future<void> setThreshold(String tankId, double litres) async {
    await _send('PUT', '/tanks/${_path(tankId)}/threshold', body: {'litres': litres});
  }

  Future<PurchaseOrder> placeReorder({required String stationId, required String tankId, required double litres}) async =>
      _order(await _send('POST', '/stations/${_path(stationId)}/purchase-orders', body: {
        'tankId': tankId,
        'litres': litres,
      }));

  void close() => _client.close();

  // ---- HTTP -------------------------------------------------------------------

  static const _unreachable = "Can't reach the server. Check that it is running, then try again.";
  static const _tooSlow = 'The server took too long to answer. Try again.';
  static const _unexpected = 'The server sent an unexpected reply.';
  static const _signInAgain = 'This sign-in has expired. Enter your email and password again.';

  /// Sends one request and returns its decoded JSON body (null for 204).
  /// Every failure becomes an [ApiException] with a user-safe message.
  Future<Object?> _send(String method, String path, {Map<String, Object?>? body}) async {
    final request = http.Request(method, Uri.parse('$_baseUrl$path'));
    if (_token != null) request.headers['authorization'] = 'Bearer $_token';
    if (body != null) {
      request.headers['content-type'] = 'application/json';
      request.body = jsonEncode(body);
    }

    final http.Response response;
    try {
      response = await http.Response.fromStream(await _client.send(request).timeout(timeout)).timeout(timeout);
    } on TimeoutException {
      throw const ApiException(_tooSlow);
    } on ApiException {
      rethrow;
    } catch (_) {
      // http.ClientException, SocketException (native) and the like: the
      // server isn't running, or the address is wrong.
      throw const ApiException(_unreachable);
    }

    Object? decoded;
    if (response.bodyBytes.isNotEmpty) {
      try {
        decoded = jsonDecode(utf8.decode(response.bodyBytes));
      } on FormatException {
        throw ApiException(_unexpected, status: response.statusCode);
      }
    }
    if (response.statusCode >= 200 && response.statusCode < 300) return decoded;

    // The server's errors are {"error": "<sentence safe to show>"}.
    final message = decoded is Map && decoded['error'] is String ? decoded['error'] as String : null;
    if (response.statusCode == 401 && _token != null && path != '/auth/login' && path != '/auth/station-login') {
      throw ApiException(message ?? 'Your session has expired. Please sign in again.', status: 401);
    }
    throw ApiException(message ?? 'Something went wrong on the server (HTTP ${response.statusCode}).',
        status: response.statusCode);
  }

  /// Ids go into URLs; the server's are numbers, but nothing typed should
  /// ever be able to change the path.
  static String _path(String id) => Uri.encodeComponent(id);

  // ---- JSON -> models -----------------------------------------------------------

  static Map<String, Object?> _map(Object? json) =>
      json is Map<String, Object?> ? json : throw const ApiException(_unexpected);

  static List<Object?> _list(Object? json) => json is List<Object?> ? json : throw const ApiException(_unexpected);

  static String _string(Object? value) => value is String ? value : throw const ApiException(_unexpected);

  static double _number(Object? value) => value is num ? value.toDouble() : throw const ApiException(_unexpected);

  static double? _numberOrNull(Object? value) => value == null ? null : _number(value);

  static DateTime _time(Object? value) {
    final parsed = DateTime.tryParse(_string(value));
    return parsed?.toLocal() ?? (throw const ApiException(_unexpected));
  }

  /// A calendar day ("2026-12-27"), as a local date with no time.
  static DateTime _day(Object? value) {
    final parsed = DateTime.tryParse(_string(value));
    return parsed == null ? throw const ApiException(_unexpected) : DateTime(parsed.year, parsed.month, parsed.day);
  }

  static int _whole(Object? value) => _number(value).toInt();

  static SalesForecast _forecast(Map<String, Object?> m) {
    if (m['available'] != true) {
      final reason = m['reason'];
      return SalesForecast.unavailable(reason is String && reason.isNotEmpty ? reason : 'No forecast yet.');
    }
    final model = _map(m['model']);
    final error = model['testError'];
    return SalesForecast(
      days: List.unmodifiable(_list(m['days']).map(_day)),
      model: ForecastModelInfo(
        trainedFor: _day(model['trainedFor']),
        hiddenNeurons: _whole(model['hiddenNeurons']),
        parameters: _whole(model['parameters']),
        trainSamples: _whole(model['trainSamples']),
        testSamples: _whole(model['testSamples']),
        epochs: _whole(model['epochs']),
        testError: error == null
            ? null
            : ForecastErrors(
                network: _number(_map(error)['network']),
                lastWeek: _number(_map(error)['lastWeek']),
                average: _number(_map(error)['average']),
              ),
      ),
      grades: List.unmodifiable([
        for (final g in _list(m['products']).map(_map))
          GradeForecast(
            fuelName: _string(g['fuelName']),
            litres: g['litres'] == null ? null : List<double>.unmodifiable(_list(g['litres']).map(_number)),
            reason: g['reason'] is String ? g['reason'] as String : null,
          ),
      ]),
      tanks: List.unmodifiable([
        for (final t in _list(m['tanks']).map(_map))
          TankOutlook(
            tankId: _string(t['tankId']),
            fuelName: _string(t['fuelName']),
            currentVolume: _number(t['currentVolume']),
            threshold: _number(t['threshold']),
            alreadyBelow: t['alreadyBelow'] == true,
            belowOn: t['belowThresholdOn'] == null ? null : _day(t['belowThresholdOn']),
            known: t['known'] == true,
          ),
      ]),
    );
  }

  static Owner _owner(Object? json) {
    final m = _map(json);
    final since = m['since'];
    return Owner(
      name: _string(m['name']),
      email: _string(m['email']),
      since: since is String ? DateTime.tryParse(since) : null,
    );
  }

  static ApiStation _station(Object? json) {
    final m = _map(json);
    final tanks = _tanks(_list(m['tanks']));
    final id = _string(m['id']);
    return ApiStation(
      station: Station(
        id: id,
        name: _string(m['name']),
        location: m['location'] is String ? m['location'] as String : '',
        status: switch (m['status']) {
          'pending' => StationStatus.pending,
          'suspended' => StationStatus.suspended,
          _ => StationStatus.active,
        },
        tanks: [
          for (final t in tanks.tanks)
            TankConfig(id: t.id, fuelName: t.fuelName, capacity: t.capacity, threshold: t.threshold),
        ],
        nozzles: _list(m['nozzles']).map(_nozzle).toList(),
      ),
      tanks: tanks.tanks,
      pendingLitres: tanks.pendingLitres,
    );
  }

  static ApiTanks _tanks(List<Object?> rows) {
    final tanks = <TankStock>[];
    final pending = <String, double>{};
    for (final m in rows.map(_map)) {
      final id = _string(m['id']);
      tanks.add(TankStock(
        id: id,
        fuelName: _string(m['fuelName']),
        currentVolume: _number(m['currentVolume']),
        capacity: _number(m['capacity']),
        threshold: _number(m['threshold']),
      ));
      pending[id] = _number(m['pendingLitres']);
    }
    return ApiTanks(List.unmodifiable(tanks), Map.unmodifiable(pending));
  }

  static Nozzle _nozzle(Object? json) {
    final m = _map(json);
    return Nozzle(
      id: _string(m['id']),
      pumpNumber: _number(m['pumpNumber']).toInt(),
      nozzleNumber: _number(m['nozzleNumber']).toInt(),
      fuelName: _string(m['fuelName']),
      litres: _number(m['litres']),
      flowRate: _number(m['flowRate']),
      lastUpdated: _time(m['lastUpdated']),
      status: switch (m['status']) {
        'dispensing' => NozzleStatus.dispensing,
        'fault' => NozzleStatus.fault,
        _ => NozzleStatus.idle,
      },
    );
  }

  static PurchaseOrder _order(Object? json) {
    final m = _map(json);
    return PurchaseOrder(
      poNumber: _string(m['poNumber']),
      date: _time(m['date']),
      tankId: _string(m['tankId']),
      fuelName: _string(m['fuelName']),
      litres: _number(m['litres']),
      vehicle: m['vehicle'] == 'self' ? DeliveryVehicle.self : DeliveryVehicle.carriage,
      status: m['status'] == 'delivered' ? PurchaseOrderStatus.delivered : PurchaseOrderStatus.pending,
    );
  }

  static VehicleLogEntry _logEntry(Object? json) {
    final m = _map(json);
    return VehicleLogEntry(
      vehicle: m['vehicle'] == 'carriage' ? DeliveryVehicle.carriage : DeliveryVehicle.self,
      fuelType: _string(m['fuelType']),
      litres: _numberOrNull(m['litres']),
      status: m['status'] == 'completed' ? LogStatus.completed : LogStatus.pending,
    );
  }
}
