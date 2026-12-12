#!/data/data/com.termux/files/usr/bin/bash
# CELLGUARD phone sensor setup in Termux (Android). Installs Python + termux-api and checks access.
# It never asks for or reads IMSI/IMEI/phone number. Requires the Termux:API *app* from the same source as Termux.
set -e
pkg update -y
pkg install -y python termux-api curl
mkdir -p ~/.cellguard && chmod 700 ~/.cellguard
echo "== cell info (needs Termux:API location 'precise, all the time' and phone permission)"
if termux-telephony-cellinfo | grep -q '"registered": *true'; then echo "OK: serving cell visible"; else
  echo "WARN: no serving cell reported - check Termux:API permissions and SIM signal"; fi
echo "== location (outdoors for the first fix)"
termux-location -p network -r last || echo "WARN: no location yet"
cat <<'MSG'

Next:
  1. Samsung: Settings > Apps > Termux and Termux:API > Battery > Unrestricted
  2. Copy cellguard_agent.py here, then store your device token:
       echo 'cgd_PASTE_TOKEN' > ~/.cellguard_token && chmod 600 ~/.cellguard_token
  3. python cellguard_agent.py --server http://LAPTOP_IP:8080 --allow-http --token-file ~/.cellguard_token doctor
  4. termux-wake-lock
     python cellguard_agent.py --server http://LAPTOP_IP:8080 --allow-http --token-file ~/.cellguard_token phone --interval 15
MSG
