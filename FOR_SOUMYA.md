# Skid to Hub — message format (for Soumya / Project Kart)

Skid ID: `SKID-B52-01`. All data is simulated demo data.

## 1. Connection

| Item | Value |
|---|---|
| Send messages to | `http://<MAC-ADDRESS>:8080/api/v1/demo/skid-event` (POST) |
| Check for reset at | `http://<MAC-ADDRESS>:8080/api/v1/demo/skid-state` (GET) |
| Key header | `Authorization: Bearer <KEY>` (or `x-device-key: <KEY>`) |
| Content type | `application/json` |

- `<MAC-ADDRESS>` and `<KEY>` will be shared by Sanjit.
- The address is plain **http://**, not https. Please use the normal `HTTPClient`
  with `WiFiClient`, not `WiFiClientSecure`.
- The skid must join our router in Station mode. It must not create its own Wi-Fi.
- Please keep the Wi-Fi name, password, address and key at the top of the code,
  so they can be changed quickly at the stall.

## 2. Message when a knob changes

```json
{
  "skid_id": "SKID-B52-01",
  "seq": 42,
  "event_type": "STATUS_CHANGE",
  "assets": {
    "MTR-01": {"stage": "S3", "knob": 43},
    "BRG-02": {"stage": "S0", "knob": 96},
    "GBX-03": {"stage": "S0", "knob": 91},
    "PMP-04": {"stage": "S0", "knob": 88},
    "FLT-05": {"stage": "S0", "knob": 93}
  }
}
```

- `stage` is `S0` to `S4`. `knob` is the knob position, 0 to 100.
- Use the machine names exactly: `MTR-01`, `BRG-02`, `GBX-03`, `PMP-04`, `FLT-05`.
- `seq` goes up by 1 for every `STATUS_CHANGE`.
- Please send all five machines in every message.
- Do not send "health" or "RUL". The hub works these out.

## 3. Rules on the skid

1. **Wait for the knob to stop.** Change the LED and send `STATUS_CHANGE` only
   after the knob has been steady for 1 second. Otherwise turning from green to
   red sends blue, yellow and orange on the way.
2. **Still-alive message.** Send the same message with `"event_type": "HEARTBEAT"`
   every 10 seconds. Every 2 seconds is too often.
3. **Start-up message.** Send `"event_type": "BOOT"` once when the skid starts.
4. **USB cable.** Print the same one-line JSON on USB-Serial at 115200 baud.
   Every JSON line must start with `{` so our laptop can pick it out.

## 4. Reset

Every 2 seconds, GET the reset address. The reply looks like this:

```json
{
  "skid_id": "SKID-B52-01",
  "resets": {"MTR-01": 3, "BRG-02": 2, "GBX-03": 2, "PMP-04": 2, "FLT-05": 2},
  "assets": {"MTR-01": "S0", "BRG-02": "S0", "GBX-03": "S0", "PMP-04": "S0", "FLT-05": "S0"}
}
```

- Remember the `resets` number of each machine.
- On the first check after start-up, only remember the numbers. Do nothing.
- When a machine's number becomes **bigger** than the one remembered:
  turn that machine's LED green and report it as `S0`.
- Keep it at `S0` until its knob is moved by more than 5. Then follow the knob again.
- A master reset raises all five numbers together.

## 5. Replies from the hub

| Reply | Meaning |
|---|---|
| 200 | Message received. |
| 400 | Message has a mistake. The reply text says what is wrong. |
| 401 | Wrong or missing key. |

## 6. Testing at your place

This hub is one Python file and needs nothing installed. You can run the same
`hub.py` on your own computer and point the skid to it:

```
python3 hub.py
```

It prints the address and a key for your computer. Open `http://localhost:8080`
to see the five machines change as you turn the knobs.

The hub also still accepts your earlier on/off format
(`"machines": {"machine1": 1, ...}`), so you can test the connection today.
