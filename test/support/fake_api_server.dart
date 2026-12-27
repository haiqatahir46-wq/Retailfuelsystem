import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:petrolpump_flutter/services/api_client.dart';
import 'package:petrolpump_flutter/services/server_address_store.dart';
import 'package:petrolpump_flutter/services/session_store.dart';

/// Keeps a Remember-me sign-in in memory instead of the device's secure
/// storage.
class MemorySessionStore implements SessionStore {
  ({String token, String server})? kept;

  MemorySessionStore([this.kept]);

  @override
  Future<({String token, String server})?> load() async => kept;

  @override
  Future<void> save({required String token, required String server}) async => kept = (token: token, server: server);

  @override
  Future<void> clear() async => kept = null;
}

/// A stand-in for the API server (server/): the same routes and JSON
/// shapes, with one owner, one station and a little state, so the client
/// and the session can be tested without the network.
class FakeApiServer {
  final requests = <String>[];
  String? token;
  double threshold = 18000;
  double pending = 2000;
  var orders = <Map<String, Object?>>[
    {
      'poNumber': 'PO-2026-0001',
      'date': '2026-10-20T05:00:00.000Z',
      'fuelName': 'Petrol',
      'tankId': '7',
      'litres': 2000.0,
      'vehicle': 'carriage',
      'status': 'pending',
    },
  ];

  /// Set to make every station-data request fail, as a down server would.
  bool failStationData = false;

  /// Two-step login, as the real server does it, with one fixed code (the
  /// real one changes every 30 seconds) and one fixed ticket.
  bool twoStep = false;
  bool twoStepSetupStarted = false;
  static const code = '123456';
  static const ticket = 'ticket-1';

  /// Where each request went (scheme://host), for the server address tests.
  final origins = <String>[];

  /// The station's vehicle log, newest first, and what the app sent last.
  var logs = <Map<String, Object?>>[
    {'id': '9', 'vehicle': 'carriage', 'fuelType': 'Diesel', 'litres': null, 'status': 'pending'},
  ];
  Map<String, Object?>? lastLogBody;

  /// Set to make Save Log refuse with this message (422).
  String? refuseLogWith;

  /// The day the owner's account was made, as the server sends it.
  String since = '2026-10-27';

  /// Set to send each sales row's revenue, as the real server does.
  bool recordedRevenue = false;

  /// Set to give the owner a second station ('4', with no tanks or
  /// nozzles yet), so one can be suspended: the last active one can't be.
  bool secondStation = false;

  /// The sales forecast: ready (forecastJson), or the real server's answer
  /// for too little history when [forecastReady] is false; [failForecast]
  /// makes it fail (500) while the rest of the station loads.
  bool forecastReady = true;
  bool failForecast = false;

  /// As backend/app/forecast.py sends it: Petrol forecast (123,969.5 L over
  /// the 7 days), Diesel not yet, and tank 7 already below its threshold.
  static const forecastJson = {
    'available': true,
    'stationId': '3',
    'days': ['2026-12-27', '2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31', '2027-01-01', '2027-01-02'],
    'model': {
      'id': '2',
      'trainedFor': '2026-12-27',
      'trainedAt': '2026-12-27T04:00:00Z',
      'window': 28,
      'horizon': 7,
      'hiddenNeurons': 16,
      'parameters': 695,
      'series': 6,
      'trainSamples': 1644,
      'validationSamples': 132,
      'testSamples': 132,
      'epochs': 402,
      'testError': {'network': 0.0356, 'lastWeek': 0.0492, 'average': 0.0626},
    },
    'products': [
      {
        'fuelName': 'Petrol',
        'ready': true,
        'litres': [17000.0, 17500.5, 18000.0, 17200.0, 19500.0, 16800.0, 17969.0],
        'total': 123969.5,
        'reason': null,
      },
      {'fuelName': 'Diesel', 'ready': false, 'litres': null, 'total': null, 'reason': 'Needs 28 days of sales history; has 12.'},
    ],
    'tanks': [
      {
        'tankId': '7',
        'fuelName': 'Petrol',
        'currentVolume': 7000.0,
        'threshold': 18000.0,
        'alreadyBelow': true,
        'belowThresholdOn': '2026-12-27',
        'known': true,
      },
    ],
  };

  /// Each station's status, as the server keeps it, and the last body sent
  /// to PATCH /stations/{id}.
  final statuses = <String, String>{'3': 'active', '4': 'active'};
  Map<String, Object?>? lastStationPatch;

  Map<String, Object?> _station(String id) => id == '3'
      ? {
          'id': '3',
          'name': 'Amir Filling, Pattoki',
          'location': 'Pattoki, Punjab',
          'status': statuses['3'],
          'tanks': [_tank],
          'nozzles': [_nozzle],
        }
      : {'id': '4', 'name': 'Lahore Fuels', 'location': 'Lahore', 'status': statuses['4'], 'tanks': [], 'nozzles': []};

  Map<String, Object?> get _tank => {
        'id': '7',
        'stationId': '3',
        'fuelName': 'Petrol',
        'capacity': 25000.0,
        'threshold': threshold,
        'currentVolume': 7000.0,
        'pendingLitres': pending,
      };

  Map<String, Object?> get _nozzle => {
        'id': '21',
        'pumpNumber': 1,
        'nozzleNumber': 1,
        'fuelName': 'Petrol',
        'litres': 42.5,
        'flowRate': 38.0,
        'lastUpdated': '2026-10-24T03:00:00.000Z',
        'status': 'dispensing',
      };

  late final client = MockClient((request) async {
    final path = request.url.path;
    requests.add('${request.method} $path${request.url.hasQuery ? '?${request.url.query}' : ''}');
    origins.add(request.url.origin);
    http.Response json(Object? body, [int status = 200]) =>
        http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json'});
    Map<String, Object?> body() => jsonDecode(request.body) as Map<String, Object?>;

    if (path == '/auth/login') {
      final sent = body();
      if (sent['password'] != 'test-password') return json({'error': 'Wrong email or password.'}, 401);
      // With two-step login on, the right password gets a ticket, no token.
      if (twoStep) return json({'twoStepRequired': true, 'ticket': ticket});
      token = 'secret-token';
      return json({
        'token': token,
        'owner': {'id': '1', 'name': 'Demo Owner', 'email': sent['email'], 'since': since},
      });
    }
    if (path == '/auth/login/two-step') {
      final sent = body();
      if (sent['ticket'] != ticket) {
        return json({'error': 'This sign-in has expired. Enter your email and password again.'}, 401);
      }
      if (sent['code'] != code) {
        return json({'error': 'Wrong code. Type the 6-digit code your authenticator app shows now.'}, 401);
      }
      token = 'secret-token';
      return json({
        'token': token,
        'owner': {'id': '1', 'name': 'Demo Owner', 'email': 'owner@parco.example'},
      });
    }
    if (path == '/auth/station-login') {
      final body = jsonDecode(request.body) as Map<String, Object?>;
      if (body['stationId'] != '3' || body['password'] != 'Station-Pass-3') {
        return json({'error': 'Wrong station ID or password.'}, 401);
      }
      token = 'station-token';
      return json({
        'token': token,
        'owner': {'id': '1', 'name': 'Demo Owner', 'email': ''},
        'station': {'id': '3', 'name': 'Amir Filling, Pattoki'},
      });
    }
    if (request.headers['authorization'] != 'Bearer $token') return json({'error': 'Please sign in.'}, 401);
    if (path == '/auth/logout') return http.Response('', 204);
    if (path == '/me') {
      // As the real server: a station sign-in gets no email, and its station.
      if (token == 'station-token') {
        return json({'id': '1', 'name': 'Demo Owner', 'email': '', 'since': since, 'stationId': '3'});
      }
      return json({'id': '1', 'name': 'Demo Owner', 'email': 'owner@parco.example', 'since': since, 'twoStep': twoStep});
    }
    if (path == '/auth/two-step/setup') {
      if (twoStep) return json({'error': 'Two-step login is already on.'}, 409);
      twoStepSetupStarted = true;
      return json({
        'secret': 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP',
        'otpauthUri': 'otpauth://totp/PARCO%20Fuel%20System%3Aowner%40parco.example'
            '?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=PARCO%20Fuel%20System',
      });
    }
    if (path == '/auth/two-step/enable') {
      if (!twoStepSetupStarted) return json({'error': 'Start two-step setup first.'}, 409);
      if (body()['code'] != code) {
        return json({'error': "That code doesn't match. Check your phone's time is right, then type the newest code."}, 422);
      }
      twoStep = true;
      twoStepSetupStarted = false;
      return json({'twoStep': true});
    }
    if (path == '/auth/two-step/disable') {
      final sent = body();
      if (sent['password'] != 'test-password') return json({'error': 'Wrong password.'}, 401);
      if (!twoStep) return json({'error': 'Two-step login is already off.'}, 409);
      if (sent['code'] != code) {
        return json({'error': 'Wrong code. Type the 6-digit code your authenticator app shows now.'}, 422);
      }
      twoStep = false;
      return json({'twoStep': false});
    }
    if (path == '/stations') {
      return json([_station('3'), if (secondStation) _station('4')]);
    }
    if (request.method == 'PATCH' && (path == '/stations/3' || (secondStation && path == '/stations/4'))) {
      final sent = body();
      lastStationPatch = sent;
      final id = path.split('/').last;
      final status = sent['status'];
      if (status is String) statuses[id] = status;
      return json(_station(id));
    }
    // Station 4 has nothing recorded yet.
    if (secondStation && path.startsWith('/stations/4/')) return json([]);
    if (failStationData && path.startsWith('/stations/3/')) {
      return json({'error': 'Something went wrong on the server.'}, 500);
    }
    if (path == '/stations/3/forecast') {
      if (failForecast) return json({'error': 'Something went wrong on the server.'}, 500);
      if (!forecastReady) {
        return json({'available': false, 'stationId': '3', 'reason': 'Needs 28 days of sales history; has 12.'});
      }
      return json(forecastJson);
    }
    if (path == '/stations/3/tanks') return json([_tank]);
    if (path == '/stations/3/nozzles') return json([_nozzle]);
    if (path == '/stations/3/vehicle-logs' && request.method == 'POST') {
      // As the real server: the nozzle must be the station's and pump that fuel.
      final sent = body();
      lastLogBody = sent;
      final refusal = refuseLogWith;
      if (refusal != null) return json({'error': refusal}, 422);
      if (sent['nozzleId'] != '21') return json({'error': 'Nozzle not found.'}, 404);
      if (sent['fuelType'] != 'Petrol') return json({'error': 'That nozzle pumps Petrol, not ${sent['fuelType']}.'}, 422);
      final litres = (sent['litres'] as num).toDouble();
      final entry = {
        'id': '${10 + logs.length}',
        'vehicle': sent['vehicle'],
        'fuelType': 'Petrol',
        'litres': litres,
        'amount': litres * 50,
        'status': sent['status'],
      };
      logs = [entry, ...logs];
      return json(entry, 201);
    }
    if (path == '/stations/3/vehicle-logs') return json(logs);
    if (path == '/stations/3/sales') {
      final period = request.url.queryParameters['period'];
      final rows = period == 'weekly' ? 7 : 1;
      return json([
        for (var i = 1; i <= rows; i++)
          {
            'label': period == 'today' ? 'Today' : 'Day $i',
            'petrolL': 1000.0 * i,
            'dieselL': 500.0,
            'octaneL': 100.0,
            // What the sales took, as the real server sends it: here at
            // older prices than the app's (Petrol 52, Diesel 47, Hi-Octane 61).
            if (recordedRevenue) ...{
              'petrolRevenue': 1000.0 * i * 52,
              'dieselRevenue': 500.0 * 47,
              'octaneRevenue': 100.0 * 61,
            },
          },
      ]);
    }
    if (path == '/stations/3/purchase-orders' && request.method == 'GET') return json(orders);
    if (path == '/stations/3/purchase-orders' && request.method == 'POST') {
      final body = jsonDecode(request.body) as Map<String, Object?>;
      final litres = (body['litres'] as num).toDouble();
      if (litres > 16000) return json({'error': 'Only 16,000 L of space left (2,000 L already on order).'}, 422);
      pending += litres;
      final order = {
        'poNumber': 'PO-2026-0002',
        'date': '2026-10-24T04:00:00.000Z',
        'fuelName': 'Petrol',
        'tankId': body['tankId'],
        'litres': litres,
        'vehicle': 'carriage',
        'status': 'pending',
      };
      orders = [order, ...orders];
      return json(order, 201);
    }
    if (path == '/tanks/7/threshold') {
      threshold = ((jsonDecode(request.body) as Map)['litres'] as num).toDouble();
      return json(_tank);
    }
    return json({'error': 'Not found.'}, 404);
  });

  ApiClient api() => ApiClient(client: client, baseUrl: 'http://api.test');
}

/// Keeps the "saved" server address in memory instead of on the device.
class MemoryAddressStore implements ServerAddressStore {
  String? saved;
  int saves = 0;

  MemoryAddressStore([this.saved]);

  @override
  Future<String?> load() async => saved;

  @override
  Future<void> save(String? address) async {
    saved = address;
    saves++;
  }
}
