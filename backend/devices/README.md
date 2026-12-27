# Station devices: from the pump to Redis

Each gas station has an **ESP32** (programmed in the Arduino IDE). It sits between the pump's microcontroller and the PARCO backend:

```
pump microcontroller --(API 1: serial lines)--> ESP32 --(API 2: HTTP over Wi-Fi)--> Python backend --> Redis
                                                     finished fills: --> Redis queue --> AI sales agent --> PostgreSQL sale
```

The ESP32 never talks to Redis directly. If it did, the Redis password would sit on every device. Anyone holding one device could then read or wipe every session, and nothing would stop a device writing another station's readings. Going through the backend, each device signs in with its own station's ID and password. It can then report only that station's nozzles, and the backend checks every value before it reaches Redis.

| File | What it is |
|---|---|
| `protocol.py` | API 1, the serial messages: the reference implementation, tested by `tests/test_device_protocol.py` |
| `station_gateway/station_gateway.ino` | The ESP32 sketch: reads API 1, sends API 2 |
| `station_gateway/config.example.h` | Settings to copy to `config.h` (Wi-Fi, server address, station ID and password) |
| `pump_simulator/pump_simulator.ino` | An Arduino Uno pretending to be the pump's microcontroller, for testing |
| `gateway_sim.py` | Plays both the microcontroller and the ESP32 on the PC: tests the APIs with no hardware |

## API 1: microcontroller → ESP32 (serial)

The serial link runs at 9600 baud, 8N1, plain ASCII. Each message is one line ending in a newline: `<type>,<fields>*<checksum>`. The checksum is two uppercase hex digits, the XOR of every character before the `*`.

| Message | Meaning | Example |
|---|---|---|
| `R,<pump>,<nozzle>,<status>,<litres>,<flow>` | A reading. The status is `D` (dispensing), `I` (idle) or `F` (fault); litres are in the current fill (2 decimals); flow is in litres per minute (1 decimal). | `R,1,1,D,12.50,32.4*09` |
| `E,<pump>,<nozzle>,<litres>` | A fill has ended, with its total litres. | `E,1,1,25.40*44` |

The ESP32 answers every line with `ACK` (accepted) or with `NAK,<reason>`:

| Reason | Meaning |
|---|---|
| `CHECKSUM` | The line was garbled on the wire. |
| `FORMAT` | It isn't a valid message. |
| `RANGE` | A number is out of range. |
| `DOWN` | Litres went down during a fill (a meter glitch). |
| `UNKNOWN` | This station has no such nozzle. |
| `BUSY` | 20 finished fills are already waiting to be sent (the network has been down). Send the `E` line again later. |

The microcontroller should send a reading **every second while dispensing**, **every 10–30 seconds while idle**, and **at once when the status changes**.

## API 2: ESP32 → backend → Redis (HTTP)

| Call | Body | Reply |
|---|---|---|
| `POST /device/login` | `{"stationId": "34", "password": "..."}` | `200 {"token": "...", "station": {...}}`, valid for 30 days |
| `GET /device/nozzles` | — | `200 [{"id": "179", "pumpNumber": 1, "nozzleNumber": 1, ...}]`: the ESP32 maps each (pump, nozzle) to its id |
| `PUT /nozzles/<id>/live` | `{"status": "dispensing", "litres": 12.5, "flowRate": 32.4}` | `204`. The backend keeps the reading in Redis (`nozzle-live:<id>`) for 5 minutes. |
| `POST /nozzles/<id>/fills` | `{"litres": 25.4}`, sent once for each `E` message | `202 {"fillId": ...}`. The fill waits in Redis (`pump-fills`) until the AI sales agent saves it as a sale. |
| `POST /device/logout` | — | `204` |

Every call after the login carries `Authorization: Bearer <token>`. The ESP32 handles the backend's replies like this:

| Reply | What the ESP32 does |
|---|---|
| **401** (the session ended, or the owner changed the password) | Signs in again, then retries once. |
| **404** | Reloads the nozzle list. |
| **422** | Drops the reading (bad values). |
| **429** | Waits: 5 wrong passwords lock the station's sign-in for 15 minutes. |
| **No network, or a 5xx** | Keeps the newest reading per nozzle and retries after 1, 2, 4 … up to 30 seconds. Finished fills are kept in their own queue, oldest first, and none is ever replaced by a newer one. |

## Setting it up

1. **Give the station its password.** On the backend PC, run `.\.venv\Scripts\python.exe -m app.station_password 34` (34 is the station's ID).
2. **Find the backend PC's address.** Run `ipconfig` and note the Wi-Fi adapter's **IPv4 address**, e.g. `192.168.1.20`.
   - The backend already listens on the whole network (`SERVER_HOST=0.0.0.0`).
   - The first time it starts, Windows asks whether to allow Python through the firewall: allow **Private networks**.
3. **Prepare the Arduino IDE.**
   - Boards Manager: install **esp32 by Espressif Systems**.
   - Library Manager: install **ArduinoJson** (version 7).
4. **Configure the ESP32 sketch.**
   - In `station_gateway/`, copy `config.example.h` to `config.h`.
   - Fill in your Wi-Fi name and password, `SERVER` (e.g. `http://192.168.1.20:8080`), and the station's ID and password.
   - `config.h` is git-ignored, so it never reaches GitHub.
5. **Upload it.** Open `station_gateway/station_gateway.ino` and pick the board **ESP32 Dev Module** and its port. Upload, then open the Serial Monitor at 115200 baud. It should print "Signed in as station 34" and "This station has N nozzles".
6. **Wire the microcontroller.**
   - Its TX goes to ESP32 pin 16 and its RX to ESP32 pin 17, with a common GND.
   - If the microcontroller works at 5 V (an Arduino Uno does), its TX must go through a voltage divider: 1 kΩ in series, 2 kΩ to GND. The ESP32 only takes 3.3 V.

To test before the real pump exists, upload `pump_simulator/pump_simulator.ino` to an Arduino Uno and wire it as described at the top of that file. It sends a 15 L fill every 20 seconds or so.

The two sketches were written for the ESP32 Arduino core 3.x and ArduinoJson 7, but **they have not been compiled or run on a board yet**: there is no Arduino toolchain on the PC they were written on. The same API calls were tested end to end with `gateway_sim.py`.

## Testing with no hardware

```powershell
.\.venv\Scripts\python.exe -m devices.gateway_sim --station 34 --password <station password>
```

It signs in as the station's device, then plays a fill on pump 1, nozzle 1, one reading a second. It also sends a meter glitch and a garbled line, which are refused (`NAK,DOWN`, `NAK,CHECKSUM`). Each line is printed with the reply and the backend's answer. Add `--fast` to skip the pauses, or `--litres 20` for a bigger fill. The reading then shows in the app's Nozzles tab.

The `E` (fill ended) line also sends the finished fill (`backend 202`). Start the AI sales agent (`start_agent.bat`) and its window shows Claude's decision. A saved fill becomes a **sale** in PostgreSQL, with its payment, stock-ledger entry and lower tank level, and shows on the app's Dashboard.
