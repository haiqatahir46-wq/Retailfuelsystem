// Copy this file to config.h (same folder) and fill in your own values.
// config.h is git-ignored, so your Wi-Fi and station passwords stay off GitHub.

#pragma once

const char* WIFI_SSID        = "YOUR_WIFI_NAME";
const char* WIFI_PASSWORD    = "YOUR_WIFI_PASSWORD";

// The PC running the backend: its Wi-Fi IPv4 address (run ipconfig on it), port 8080.
const char* SERVER           = "http://192.168.1.20:8080";

// This gas station's own ID and password. Set the password on the PC with:
//   .\.venv\Scripts\python.exe -m app.station_password 34
const char* STATION_ID       = "34";
const char* STATION_PASSWORD = "YOUR_STATION_PASSWORD";

// The serial link to the pump's microcontroller.
const int  PUMP_RX   = 16;    // ESP32 pin wired to the microcontroller's TX
const int  PUMP_TX   = 17;    // ESP32 pin wired to the microcontroller's RX
const long PUMP_BAUD = 9600;
