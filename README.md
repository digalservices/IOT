# ODIRA Demo Hub — Step 1

A small program for your Mac. It receives messages from the 5-asset model,
saves them, and shows the five machines on a test page.

All data is **simulated demo data**. The test page is for you and your team,
not for visitors.

## What is in this folder

| File | What it is for |
|---|---|
| `hub.py` | The main program. Start this. |
| `send_test.py` | Sends made-up messages, so you can test without the model. |
| `run_checks.py` | Checks that everything works. Prints PASS or FAIL. |
| `FOR_SOUMYA.md` | The message format and rules to give to Soumya. |

Nothing needs to be installed. It uses the Python that is already on a Mac.

## How to start

1. Unzip the folder. Put it somewhere easy, for example on the Desktop.
2. Open the **Terminal** app.
3. Type `cd ` (with a space after it), drag the folder into the Terminal window, and press Enter.
4. Type this and press Enter:

   ```
   python3 hub.py
   ```

5. If the Mac asks "Do you want to allow incoming connections?", click **Allow**.
   Without this, the model cannot reach your Mac.
6. Open this in your browser: **http://localhost:8080**

Leave the Terminal window open. To stop the program, press **Control + C**.

When it starts, the Terminal shows three things to give to Soumya:
the address for messages, the address for reset, and the key.

## Run in Coolify

Deploy this repository as a Docker application. The included `Dockerfile`
starts the hub on port **8080**. Set the application's exposed port to `8080`
in Coolify, and add persistent storage mounted at **`/data`** so the device
key and saved messages survive redeploys. The mounted directory must be
writable by the container user (UID `10001`).

To show the public address in the startup logs instead of the container's
internal IP, add the environment variable `ODIRA_PUBLIC_URL` in Coolify and
set it to the domain configured for this app, for example
`https://hub.example.com` (no trailing slash). Coolify must route that domain
to the app's port `8080`.

Open the test page over HTTPS and enter the device key in **Device key for
remote controls**, then select **Use key in this tab**. The key is kept only
for that browser tab and sent with manual simulation/reset requests. Local
controls on the hub computer continue to work without entering a key.

The device key is printed in the container logs on startup. Share it only
with the model sender.

## How to test without the model

Keep `hub.py` running. Open a **second** Terminal window, go to the same folder, and try:

```
python3 send_test.py MTR-01 S3 --knob 43
python3 send_test.py --walk
python3 send_test.py MTR-01 S3 --wrong-key
```

- The first one turns MTR-01 orange on the test page.
- The second one moves MTR-01 slowly from S0 to S4.
- The third one must be refused. That shows the key check works.

You can also press the S0 to S4 buttons on the test page. This is the
on-screen backup if the model fails at the stall.

## How to check everything at once

```
python3 run_checks.py
```

It should end with "25 of 25 checks passed". It uses its own empty data,
so it does not disturb your running hub.

## The key

- The key is made on your Mac the first time you start the program.
- It is saved in `data/config.json` and shown in the Terminal.
- Give it only to Soumya, directly. Do not post it in a group.
- To make a new key: stop the program, delete `data/config.json`, and start again.
  Then give Soumya the new key.

## Keep your Mac's address fixed

The model sends to your Mac's address on the Wi-Fi (for example `192.168.1.23`).
If this address changes, the model cannot find the Mac.

- In the booth router's settings, reserve one address for this Mac.
- The model works only on **2.4 GHz** Wi-Fi. Make sure the router has it switched on.
- Use the same Wi-Fi name and password for testing and at the stall.

## To clear all saved data

Stop the program and delete the file `data/hub.db`. Start again.
The key stays the same.

## What comes next

- Step 2: work out health, days left and cost for the motor/bearing case.
- Step 3: the visitor screen for the TV, and the case from alert to close.
- Step 4: WhatsApp messages.
- Later: the USB cable backup, for when Wi-Fi fails.
"# IOT" 
