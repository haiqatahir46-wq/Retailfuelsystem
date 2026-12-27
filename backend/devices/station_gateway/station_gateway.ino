// PARCO station gateway: an ESP32 (programmed in the Arduino IDE) between a
// pump's microcontroller and the PARCO backend.
//
//   microcontroller --(API 1: serial lines)--> this ESP32 --(API 2: HTTP over Wi-Fi)--> backend --> Redis
//
// API 1 (serial, 9600 baud, one line each, see devices/protocol.py):
//   R,<pump>,<nozzle>,<D|I|F>,<litres>,<flow>*<checksum>   a reading
//   E,<pump>,<nozzle>,<litres>*<checksum>                  a fill has ended
// Every line gets a reply: ACK, or NAK,<CHECKSUM|FORMAT|RANGE|DOWN|UNKNOWN|BUSY>.
// ACK means accepted: the reading is then delivered to the backend in the
// background, and kept (the newest per nozzle) while the network is down.
// A finished fill is kept in a queue of its own (none is ever replaced by a
// newer one) until the backend has it; BUSY means 20 are already waiting.
//
// API 2 (HTTP, JSON):
//   POST /device/login        {"stationId","password"} -> {"token"}
//   GET  /device/nozzles      which nozzle id each (pump, nozzle) has
//   PUT  /nozzles/<id>/live   {"status","litres","flowRate"} -> kept in Redis 5 minutes
//   POST /nozzles/<id>/fills  {"litres"} -> 202: queued for the AI sales agent, which saves the sale
//
// Needs: the "esp32" boards package (Boards Manager) and the ArduinoJson
// library, version 7 (Library Manager). Copy config.example.h to config.h
// (same folder), put your Wi-Fi and station details in it, then upload.
// config.h is git-ignored, so the passwords never reach the repository.

#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>

#include "config.h"  // WIFI_SSID, WIFI_PASSWORD, SERVER, STATION_ID, STATION_PASSWORD, PUMP_RX, PUMP_TX, PUMP_BAUD

struct Nozzle {
  int pump;
  int nozzle;
  String id;           // the backend's nozzle id
  float lastLitres;    // in the current fill, to catch litres going down
  bool pending;        // a reading waiting to be delivered
  String status;
  float litres;
  float flow;
};

const int MAX_NOZZLES = 40;
Nozzle nozzles[MAX_NOZZLES];
int nozzleCount = 0;

// Finished fills waiting to be sent, oldest first. Each one is a sale, so
// unlike readings, a newer fill never replaces an older one.
struct FinishedFill {
  String nozzleId;
  float litres;
};
const int MAX_FILLS = 20;
FinishedFill fills[MAX_FILLS];
int fillHead = 0, fillCount = 0;

String token;                    // from POST /device/login
String lineBuffer;               // the serial line being received
unsigned long retryAt = 0;       // after a failure, wait until then
unsigned long backoffMs = 1000;  // 1 s, doubling up to 30 s

bool timeHasCome(unsigned long when) { return (long)(millis() - when) >= 0; }  // safe across millis() wrap

// ---------------------------------------------------------------- Wi-Fi and HTTP

void connectWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Wi-Fi");
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) {
    delay(500);
    Serial.print('.');
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.println(" connected, IP " + WiFi.localIP().toString());
  } else {
    Serial.println(" not connected yet, will retry");
  }
}

// One HTTP request. Returns the status code (negative: network error) and the reply body.
int request(const char* method, const String& path, const String& body, String& reply) {
  HTTPClient http;
  http.setTimeout(10000);
  http.begin(String(SERVER) + path);
  http.addHeader("Content-Type", "application/json");
  if (token.length() > 0) http.addHeader("Authorization", "Bearer " + token);
  int code = http.sendRequest(method, body);
  reply = code > 0 ? http.getString() : "";
  http.end();
  return code;
}

// ---------------------------------------------------------------- API 2: the backend

bool login() {
  JsonDocument doc;
  doc["stationId"] = STATION_ID;
  doc["password"] = STATION_PASSWORD;
  String body, reply;
  serializeJson(doc, body);
  token = "";
  int code = request("POST", "/device/login", body, reply);
  if (code == 200) {
    JsonDocument answer;
    if (!deserializeJson(answer, reply)) {
      token = answer["token"].as<String>();
      Serial.println("Signed in as station " + String(STATION_ID));
      backoffMs = 1000;
      return true;
    }
  }
  Serial.printf("Sign-in failed (%d): %s\n", code, reply.c_str());
  // 429: 5 wrong passwords locked the station for 15 minutes; otherwise back off.
  retryAt = millis() + (code == 429 ? 60000UL : backoffMs);
  backoffMs = min(backoffMs * 2, 30000UL);
  return false;
}

bool loadNozzles() {
  String reply;
  int code = request("GET", "/device/nozzles", "", reply);
  if (code == 401 && login()) code = request("GET", "/device/nozzles", "", reply);
  if (code != 200) {
    Serial.printf("Could not load the nozzles (%d)\n", code);
    return false;
  }
  JsonDocument doc;
  if (deserializeJson(doc, reply)) return false;
  nozzleCount = 0;
  for (JsonObject n : doc.as<JsonArray>()) {
    if (nozzleCount == MAX_NOZZLES) break;
    Nozzle& z = nozzles[nozzleCount++];
    z.pump = n["pumpNumber"];
    z.nozzle = n["nozzleNumber"];
    z.id = n["id"].as<String>();
    z.lastLitres = 0;
    z.pending = false;
  }
  Serial.printf("This station has %d nozzles\n", nozzleCount);
  return true;
}

// Sends the waiting readings, the newest per nozzle. On a network error it
// keeps them and tries again later (1 s, 2 s, 4 s ... up to 30 s).
void deliver() {
  if (!timeHasCome(retryAt)) return;
  for (int i = 0; i < nozzleCount; i++) {
    Nozzle& z = nozzles[i];
    if (!z.pending) continue;
    JsonDocument doc;
    doc["status"] = z.status;
    doc["litres"] = serialized(String(z.litres, 2));
    doc["flowRate"] = serialized(String(z.flow, 1));
    String body, reply;
    serializeJson(doc, body);
    String path = "/nozzles/" + z.id + "/live";
    int code = request("PUT", path, body, reply);
    if (code == 401 && login()) code = request("PUT", path, body, reply);  // session ended: sign in again
    if (code == 204) {                // kept in Redis
      z.pending = false;
      backoffMs = 1000;
    } else if (code == 404) {         // the nozzle was removed: reload the list
      z.pending = false;
      loadNozzles();
      return;
    } else if (code == 422) {         // the backend refused the values
      z.pending = false;
      Serial.println("Refused: " + reply);
    } else {                          // no network or a server error: try again later
      Serial.printf("Backend not reachable (%d), retrying in %lu s\n", code, backoffMs / 1000);
      retryAt = millis() + backoffMs;
      backoffMs = min(backoffMs * 2, 30000UL);
      return;
    }
  }
}

// Sends the finished fills, oldest first; each one waits in the backend's
// queue for the AI sales agent. On a network error the fill stays here.
void deliverFills() {
  while (fillCount > 0 && timeHasCome(retryAt)) {
    FinishedFill& f = fills[fillHead];
    JsonDocument doc;
    doc["litres"] = serialized(String(f.litres, 2));
    String body, reply;
    serializeJson(doc, body);
    String path = "/nozzles/" + f.nozzleId + "/fills";
    int code = request("POST", path, body, reply);
    if (code == 401 && login()) code = request("POST", path, body, reply);  // session ended: sign in again
    if (code == 202 || code == 404 || code == 422) {
      if (code == 202) backoffMs = 1000;                // queued for the agent
      else Serial.println("Fill refused: " + reply);    // a removed nozzle, or bad values
      fillHead = (fillHead + 1) % MAX_FILLS;
      fillCount--;
      if (code == 404) loadNozzles();
    } else {                                            // no network or a server error: keep it
      Serial.printf("Backend not reachable (%d), fill kept, retrying in %lu s\n", code, backoffMs / 1000);
      retryAt = millis() + backoffMs;
      backoffMs = min(backoffMs * 2, 30000UL);
      return;
    }
  }
}

// ---------------------------------------------------------------- API 1: the microcontroller

String checksumOf(const String& body) {
  byte value = 0;
  for (unsigned int i = 0; i < body.length(); i++) value ^= (byte)body[i];
  char hex[3];
  snprintf(hex, sizeof hex, "%02X", value);
  return String(hex);
}

// Digits with at most maxWhole before the point and maxDecimals after it.
bool isAmount(const String& s, int maxWhole, int maxDecimals) {
  int point = s.indexOf('.');
  int whole = point < 0 ? s.length() : point;
  int decimals = point < 0 ? 0 : s.length() - point - 1;
  if (whole < 1 || whole > maxWhole || decimals > maxDecimals || (point >= 0 && decimals == 0)) return false;
  for (unsigned int i = 0; i < s.length(); i++) {
    if ((int)i != point && !isDigit(s[i])) return false;
  }
  return true;
}

bool isSmallNumber(const String& s) {  // 1 to 99
  return (s.length() == 1 && s[0] >= '1' && s[0] <= '9') ||
         (s.length() == 2 && s[0] >= '1' && s[0] <= '9' && isDigit(s[1]));
}

Nozzle* findNozzle(int pump, int nozzle) {
  for (int i = 0; i < nozzleCount; i++) {
    if (nozzles[i].pump == pump && nozzles[i].nozzle == nozzle) return &nozzles[i];
  }
  return nullptr;
}

// Checks one line and queues its reading. Returns the reply: ACK or NAK,<reason>.
String handleLine(String line) {
  line.trim();
  int star = line.lastIndexOf('*');
  if (star < 0 || (int)line.length() - star - 1 != 2) return "NAK,FORMAT";
  String body = line.substring(0, star);
  String given = line.substring(star + 1);
  given.toUpperCase();
  if (checksumOf(body) != given) return "NAK,CHECKSUM";

  String f[6];
  int count = 0, start = 0;
  for (int i = 0; i <= (int)body.length(); i++) {
    if (i == (int)body.length() || body[i] == ',') {
      if (count == 6) return "NAK,FORMAT";  // too many fields
      f[count++] = body.substring(start, i);
      start = i + 1;
    }
  }

  bool isReading = f[0] == "R" && count == 6;
  bool isFillEnd = f[0] == "E" && count == 4;
  if (!isReading && !isFillEnd) return "NAK,FORMAT";
  if (!isSmallNumber(f[1]) || !isSmallNumber(f[2])) return "NAK,FORMAT";
  String status = "idle";
  float litres = 0, flow = 0;
  if (isReading) {
    if (f[3] == "D") status = "dispensing";
    else if (f[3] == "I") status = "idle";
    else if (f[3] == "F") status = "fault";
    else return "NAK,FORMAT";
    if (!isAmount(f[4], 5, 2) || !isAmount(f[5], 3, 1)) return "NAK,RANGE";
    litres = f[4].toFloat();
    flow = f[5].toFloat();
  } else {
    if (!isAmount(f[3], 5, 2)) return "NAK,RANGE";
    litres = f[3].toFloat();
  }

  Nozzle* z = findNozzle(f[1].toInt(), f[2].toInt());
  if (z == nullptr) {             // a nozzle added since start-up?
    loadNozzles();
    z = findNozzle(f[1].toInt(), f[2].toInt());
    if (z == nullptr) return "NAK,UNKNOWN";
  }
  if (status == "dispensing" && litres < z->lastLitres) return "NAK,DOWN";  // a meter glitch
  if (isFillEnd && litres > 0) {
    if (fillCount == MAX_FILLS) return "NAK,BUSY";  // the microcontroller sends it again later
    fills[(fillHead + fillCount) % MAX_FILLS] = {z->id, litres};
    fillCount++;
  }
  z->lastLitres = status == "dispensing" ? litres : 0;
  // A fill's end shows the finished fill on the nozzle, now idle, and
  // queues it for the backend (deliverFills).
  z->status = status;
  z->litres = litres;
  z->flow = flow;
  z->pending = true;              // the newest reading wins
  return "ACK";
}

// ---------------------------------------------------------------- Arduino

void setup() {
  Serial.begin(115200);           // the USB serial monitor, for messages
  Serial2.setRxBufferSize(1024);
  Serial2.begin(PUMP_BAUD, SERIAL_8N1, PUMP_RX, PUMP_TX);
  connectWifi();
  if (login()) loadNozzles();
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWifi();

  while (Serial2.available()) {
    char c = Serial2.read();
    if (c == '\n') {
      String reply = handleLine(lineBuffer);
      Serial2.print(reply + "\n");
      Serial.println(lineBuffer + "  -> " + reply);
      lineBuffer = "";
    } else if (c != '\r') {
      if (lineBuffer.length() < 96) lineBuffer += c;
      else lineBuffer = "";       // far too long: drop it; the rest fails its checksum
    }
  }

  if (WiFi.status() != WL_CONNECTED) return;
  if (token.length() == 0) {
    if (timeHasCome(retryAt) && login()) loadNozzles();
  } else {
    deliver();
    deliverFills();
  }
}
