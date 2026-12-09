// PARCO pump simulator: an Arduino Uno pretending to be a pump's
// microcontroller, for testing the station gateway (station_gateway.ino)
// before the real pump is connected.
//
// It speaks API 1 (see devices/protocol.py) on pins 10 (RX) and 11 (TX):
//   every 10 s while idle:   R,1,1,I,0.00,0.0*<checksum>
//   during a fill, every 1 s: R,1,1,D,<litres>,<flow>*<checksum>
//   when the fill ends:      E,1,1,<litres>*<checksum>
// and prints every line it sends, and every reply (ACK/NAK), on the USB
// serial monitor at 115200 baud.
//
// Wiring to the ESP32 (common ground!):
//   Uno pin 11 (TX) -> 1 kOhm -> ESP32 pin 16 (RX), with 2 kOhm from ESP32 pin 16 to GND
//                      (the ESP32 takes 3.3 V, the Uno sends 5 V)
//   Uno pin 10 (RX) <- ESP32 pin 17 (TX)
//   Uno GND         -- ESP32 GND

#include <SoftwareSerial.h>

SoftwareSerial link(10, 11);  // RX, TX

const int PUMP = 1;
const int NOZZLE = 1;
const float FILL_LITRES = 15.0;   // each simulated fill dispenses this much
const unsigned long IDLE_MS = 20000;

String checksumOf(const String& body) {
  byte value = 0;
  for (unsigned int i = 0; i < body.length(); i++) value ^= (byte)body[i];
  char hex[3];
  snprintf(hex, sizeof hex, "%02X", value);
  return String(hex);
}

void sendLine(const String& body) {
  String line = body + "*" + checksumOf(body);
  link.print(line + "\n");
  Serial.println("sent:  " + line);
}

void sendReading(char status, float litres, float flow) {
  sendLine("R," + String(PUMP) + "," + String(NOZZLE) + "," + status + "," +
           String(litres, 2) + "," + String(flow, 1));
}

void printReplies() {
  static String reply;
  while (link.available()) {
    char c = link.read();
    if (c == '\n') {
      Serial.println("reply: " + reply);
      reply = "";
    } else if (c != '\r') {
      reply += c;
    }
  }
}

// Waits [ms] while still printing the replies.
void wait(unsigned long ms) {
  unsigned long start = millis();
  while (millis() - start < ms) printReplies();
}

void setup() {
  Serial.begin(115200);
  link.begin(9600);
  randomSeed(analogRead(A0));
  Serial.println("PARCO pump simulator: pump " + String(PUMP) + ", nozzle " + String(NOZZLE));
}

void loop() {
  // Idle for a while, reporting every 10 s.
  for (unsigned long t = 0; t < IDLE_MS; t += 10000) {
    sendReading('I', 0, 0);
    wait(10000);
  }
  // A fill at about 30 litres a minute, reported every second.
  float litres = 0;
  while (litres < FILL_LITRES) {
    float flow = random(280, 341) / 10.0;   // 28.0 to 34.0 L/min
    litres = min(litres + flow / 60.0, FILL_LITRES);
    sendReading('D', litres, flow);
    wait(1000);
  }
  sendLine("E," + String(PUMP) + "," + String(NOZZLE) + "," + String(litres, 2));
  wait(1000);
}
