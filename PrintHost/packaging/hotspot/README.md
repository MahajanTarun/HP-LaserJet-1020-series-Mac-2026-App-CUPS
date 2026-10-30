# Guest network and print Wi-Fi setup notes

The Print Host app shows the Wi-Fi join QR and the app QR, but it does **not**
create an access point, DHCP, DNS, NAT, or internet sharing. Choose one of these
setups.

## Recommended: managed guest SSID/VLAN

If the venue router supports guest VLANs, use that instead of an AP on the
printer computer. This provides isolation and lets the network operator issue
time-limited guest access.

1. Create a dedicated guest SSID/VLAN, enable client isolation, and configure a
   static/reserved printer-host address on that VLAN (example `10.42.0.10`).
2. Set a guest passphrase or enable the controller's temporary voucher/PPSK
   feature. The app can show one shared passphrase; router-issued per-customer
   vouchers are created/expired by the router, not by Print Host.
3. Configure the router ACL/firewall in this order:
   - allow guest DHCP and DNS to the router;
   - allow guest clients to `<printer-host-ip>:8090/TCP`;
   - deny guest-to-guest/client traffic;
   - deny guest traffic to all other venue LAN/RFC1918 addresses, including the
     printer admin UI and CUPS/IPP port `631`;
   - optionally allow controlled WAN traffic if an authorized online payment
     provider is later introduced.
4. Set the host firewall to allow TCP `8090` from the guest subnet and the
   management subnet only. The app never needs guest clients to reach CUPS.
5. Put only the management subnet and loopback in `server.trusted_lan_cidrs`.
   That setting restricts `/operator` and its APIs by the direct peer IP. Do not
   include the guest subnet; forwarded headers are not trusted.
6. Set the display fields:

   ```toml
   [server]
   hotspot_ssid = "PrintHost-Venue"
   hotspot_url = "http://10.42.0.10:8090"
   trusted_lan_cidrs = ["127.0.0.1/32", "::1/128", "192.168.1.0/24"]
   ```

   Put the current shared WPA passphrase in the service-manager environment as
   `PRINT_HOST_HOTSPOT_PASSWORD`, not in TOML. Configure it in the router's
   voucher/guest service if expiring access is required.
7. Test from a guest device: the customer site and upload should work, while
   other LAN addresses, CUPS, and `/operator` should not.

The app's Wi-Fi QR supports a shared SSID/password only. For voucher-based
expiry, the controller may show its captive portal after joining; users then
enter the router-issued voucher before the Print Host QR can be reached. A
per-customer PPSK/Wi-Fi QR requires a future controller integration.

## Fallback: travel router

This is the most reliable option for an HP 1020 host and avoids fighting the
host's only Wi-Fi adapter.

1. Connect the printer host to the travel router by Ethernet (or as a Wi-Fi
   client, if the router supports concurrent client + AP mode).
2. Set the router's Wi-Fi name and an 8–63 character WPA2 passphrase.
3. Give the printer host a static address, for example `10.42.0.1`.
4. Set:

   ```bash
   export PRINT_HOST_HOTSPOT_SSID='PrintHost-Venue'
   export PRINT_HOST_HOTSPOT_URL='http://10.42.0.1:8090'
   export PRINT_HOST_HOTSPOT_PASSWORD='the-same-passphrase'
   ```

5. Enable client isolation (AP isolation) if the router offers it. Do not
   bridge the guest AP into the venue LAN if you can avoid it.
6. Make sure the app listens on the print-network interface: use
   `bind_host = "0.0.0.0"` or the AP address, never `127.0.0.1`.
7. If real online payments are used, give the router an upstream internet link;
   otherwise it can be fully offline.

## Linux (NetworkManager example)

This assumes a dedicated Wi-Fi interface (`wlan0`) and an upstream link on
Ethernet. `ipv4.method shared` provides DHCP/NAT; omit NAT if you want an
offline-only print network and configure DHCP/DNS separately.

```bash
export PRINT_HOST_HOTSPOT_PASSWORD='a-long-shared-passphrase'

nmcli connection add type wifi ifname wlan0 con-name PrintHost-AP \
  autoconnect no ssid 'PrintHost-Venue'
nmcli connection modify PrintHost-AP \
  802-11-wireless.mode ap \
  802-11-wireless.band bg \
  ipv4.method shared \
  ipv4.addresses 10.42.0.1/24 \
  wifi-sec.key-mgmt wpa-psk \
  wifi-sec.psk "$PRINT_HOST_HOTSPOT_PASSWORD"
nmcli connection up PrintHost-AP
```

Set `hotspot_url = "http://10.42.0.1:8090"` and `hotspot_ssid =
"PrintHost-Venue"` in the app config. Put the password only in the service
environment.

Check from a phone: join the network, open `http://10.42.0.1:8090`, and start a
mock session. If the address does not load, check the interface address,
host firewall, and AP client isolation.

## macOS (Internet Sharing)

macOS Internet Sharing can share an Ethernet uplink over Wi-Fi. It shares the
same Wi-Fi radio, so it is not suitable when the Mac is also connected to the
venue Wi-Fi.

1. System Settings → General → Sharing → Internet Sharing.
2. Share from **Ethernet** to **Wi-Fi**.
3. Set the network name and WPA2 password.
4. Turn on Internet Sharing and note the address macOS assigns (commonly
   `192.168.2.1`).
5. Set `hotspot_url` to that address plus the Print Host port, e.g.
   `http://192.168.2.1:8090`.
6. Allow port `8090` in the macOS firewall for the local network.

A travel router is usually easier and gives better client isolation.

## Security checklist

- Use WPA2/WPA3 with a passphrase of at least 8 characters; rotate it when the
  venue changes it.
- Prefer the managed guest VLAN rules in `../guest-network/README.md`; they
  allow only the Print Host port and block the rest of the LAN.
- Enable AP/client isolation.
- Do not bridge the print network into the venue LAN or guest network.
- Firewall the operator page so print-Wi-Fi clients cannot reach `/operator`.
- Keep the SSID/password out of the repository, TOML file, database, logs, and
  backups. The app reads the password from `PRINT_HOST_HOTSPOT_PASSWORD` only to
  render the QR.
- Remember that anyone who can see the main screen can see the Wi-Fi password;
  that is the intended sharing model for a nearby-customer hotspot.
- Test with a phone on mobile data, not just a second device already on the LAN.
