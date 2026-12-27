"""Simulates a station's hardware: the pump's microcontroller and the Arduino.

    python -m devices.gateway_sim --station 34 --password <station password>

It plays a fill on one nozzle exactly as the hardware will:
- the microcontroller side writes serial lines (API 1, devices/protocol.py);
- the Arduino side checks each line, answers ACK or NAK, and sends the
  readings to the backend over HTTP (API 2), which keeps them in Redis;
- when the fill ends, it sends the finished fill too, which waits in Redis
  for the AI sales agent (python -m agent) to save it as a sale.

Use it to test the backend and the app before the hardware exists. The
station needs its own password first (python -m app.station_password <id>).
The Arduino sketch in station_gateway/ follows the same steps.
"""
from __future__ import annotations

import argparse
import random
import sys
import time

import httpx

from .protocol import FillEnd, ProtocolError, Reading, fill_end, parse, reading


class Gateway:
    """The Arduino's side: serial lines in, HTTP calls out."""

    def __init__(self, server: str, station: str, password: str):
        self.http = httpx.Client(base_url=server, timeout=15)
        self.station, self.password = station, password
        self.token = ""
        self.nozzle_ids: dict[tuple[int, int], str] = {}
        self.last_litres: dict[tuple[int, int], float] = {}

    # ---- API 2: Arduino -> backend --------------------------------------------

    def login(self) -> None:
        """POST /device/login with the station's own ID and password."""
        r = self.http.post("/device/login", json={"stationId": self.station, "password": self.password})
        if r.status_code != 200:
            raise SystemExit(f"Sign-in refused ({r.status_code}): {r.json().get('error')}")
        self.token = r.json()["token"]
        print(f"  Arduino -> backend: POST /device/login -> 200, signed in to {r.json()['station']['name']}")

    def load_nozzles(self) -> None:
        """GET /device/nozzles: which nozzle id is each (pump, nozzle)."""
        r = self._call("GET", "/device/nozzles")
        self.nozzle_ids = {(n["pumpNumber"], n["nozzleNumber"]): n["id"] for n in r.json()}
        print(f"  Arduino -> backend: GET /device/nozzles -> {r.status_code}, {len(self.nozzle_ids)} nozzles")

    def send(self, key: tuple[int, int], status: str, litres: float, flow: float) -> int:
        """PUT /nozzles/<id>/live: the backend keeps it in Redis for 5 minutes."""
        body = {"status": status, "litres": round(litres, 2), "flowRate": round(flow, 1)}
        r = self._call("PUT", f"/nozzles/{self.nozzle_ids[key]}/live", json=body)
        return r.status_code

    def send_fill(self, key: tuple[int, int], litres: float) -> int:
        """POST /nozzles/<id>/fills: the finished fill joins the AI sales agent's queue (202)."""
        r = self._call("POST", f"/nozzles/{self.nozzle_ids[key]}/fills", json={"litres": round(litres, 2)})
        return r.status_code

    def logout(self) -> None:
        self._call("POST", "/device/logout")

    def _call(self, method: str, path: str, **kwargs) -> httpx.Response:
        """One request; on 401 (session expired or password changed) sign in
        again and retry once, as the Arduino does."""
        for attempt in range(2):
            r = self.http.request(method, path, headers={"Authorization": f"Bearer {self.token}"}, **kwargs)
            if r.status_code != 401 or attempt:
                return r
            self.login()
        return r

    # ---- API 1: serial line in -> reply out ------------------------------------

    def handle_line(self, line: str) -> tuple[str, int | None]:
        """Checks one line from the microcontroller and sends it on. Returns
        the reply for the microcontroller (ACK = accepted, or NAK,<reason>)
        and the backend's HTTP status (None when nothing was sent). The real
        Arduino replies at once and delivers in the background, retrying
        while the network is down; this simulator just sends straight away."""
        try:
            message = parse(line)
        except ProtocolError as error:
            return f"NAK,{error.reason}", None
        key = (message.pump, message.nozzle)
        if key not in self.nozzle_ids:
            self.load_nozzles()  # a nozzle added since start-up?
            if key not in self.nozzle_ids:
                return "NAK,UNKNOWN", None
        if isinstance(message, Reading):
            last = self.last_litres.get(key, 0.0)
            if message.status == "dispensing" and message.litres < last:
                return "NAK,DOWN", None  # a meter glitch: litres can't fall during a fill
            self.last_litres[key] = message.litres if message.status == "dispensing" else 0.0
            code = self.send(key, message.status, message.litres, message.flow)
        else:  # FillEnd: show the finished fill (the nozzle is idle), then queue it for the AI sales agent
            self.last_litres[key] = 0.0
            self.send(key, "idle", message.litres, 0.0)
            code = self.send_fill(key, message.litres)
        return "ACK", code


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m devices.gateway_sim", description=__doc__.split("\n\n")[0])
    parser.add_argument("--server", default="http://localhost:8080")
    parser.add_argument("--station", required=True, help="the station ID, as GET /stations lists it")
    parser.add_argument("--password", required=True, help="the station's own password")
    parser.add_argument("--pump", type=int, default=1)
    parser.add_argument("--nozzle", type=int, default=1)
    parser.add_argument("--litres", type=float, default=10.0, help="how much the simulated fill dispenses")
    parser.add_argument("--fast", action="store_true", help="no 1-second pause between readings")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")

    gateway = Gateway(args.server, args.station, args.password)
    print("Arduino starts up:")
    gateway.login()
    gateway.load_nozzles()

    # The microcontroller: idle, then a fill at ~30 L/min reported every second, then the end.
    lines = [reading(args.pump, args.nozzle, "idle", 0, 0)]
    litres = 0.0
    while litres < args.litres:
        flow = round(random.uniform(28, 34), 1)
        litres = min(round(litres + flow / 60, 2), args.litres)
        lines.append(reading(args.pump, args.nozzle, "dispensing", litres, flow))
    glitch = reading(args.pump, args.nozzle, "dispensing", max(litres - 1, 0), 30.0)  # litres fell mid-fill
    lines += [glitch, fill_end(args.pump, args.nozzle, litres),
              "R,1,1,D,12.50,32.4*0A\n"]  # garbled on the wire

    print(f"\nPump {args.pump}, nozzle {args.nozzle} fills {args.litres:g} L:")
    for line in lines:
        reply, code = gateway.handle_line(line)
        sent = f"backend {code}" if code is not None else "not sent"
        print(f"  microcontroller -> Arduino: {line.strip():<28} reply: {reply:<13} {sent}")
        if not args.fast:
            time.sleep(1)
    gateway.logout()
    print("\nDone. The finished fill (backend 202) waits for the AI sales agent: its window shows the decision,")
    print(f"and GET /stations/{args.station}/fills lists it. The Nozzles tab shows the reading (it refreshes every 60 s).")


if __name__ == "__main__":
    main()
