# Sample files (test network only)

These files let you try CELLGUARD's live features without a phone or a tower database. They use the **3GPP test
network code 001-01**, which no real operator uses, and fictitious cell identities and positions. They are not
loaded automatically: you choose to import or replay them, and you can delete them afterwards like any other data.

| File | What it is | How to use it |
|---|---|---|
| `reference_towers_test_plmn_001-01.csv` | 4 reference cells in OpenCelliD CSV format | **Settings & Admin → Data sources → Import OpenCelliD CSV** (licence reference e.g. `sample, test PLMN`) |
| `../tools/agent/samples/phone_walk_gps.json` | an 8-minute walk recorded in the format of `cellguard_agent.py phone --save`: 16 captures, each with the phone's cells and a GPS fix | `python tools/agent/cellguard_agent.py --server http://127.0.0.1:8080 replay tools/agent/samples/phone_walk_gps.json` with a phone sensor's token |

What you should see after importing the CSV and then replaying the walk:
* **Cellular Tower Map:** the imported reference cells (ESTIMATED, circle = reported range), plus cell 308994. That
  cell is not in the reference list, so its position is estimated from the walk: a signal-weighted centroid of the
  GPS fixes where the phone was served by it, with the stated precision.
* **Alert Center:** an *unknown cell* observation for 308994 (UNCLASSIFIED: reference lists are incomplete, so this
  is weak evidence on its own).
* **Signal Analytics / Cell Information:** the RSRP, RSRQ, SINR and RSSI the phone reported, labelled VERIFIED_SOURCE
  (uncalibrated handset).

For your real area, use the OpenCelliD API key (Live Monitor → Fetch area) or a CSV export for your country from
opencellid.org, and a real phone (see `docs/PHONE_AND_TOWERS.md`).
