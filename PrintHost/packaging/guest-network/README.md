# Guest network deployment

Use a **managed guest SSID/VLAN** on the venue router or AP. This is safer than
making the printer computer an access point because the network owner controls
isolation, DHCP/DNS, internet access, and temporary guest vouchers.

## Target topology

```text
Guest phone  ──Wi-Fi──►  Guest VLAN / SSID
                              │
                              │  allow only 10.42.0.10:8090/TCP
                              ▼
                        Print Host (10.42.0.10:8090)
                              │
                              │  CUPS/ipp 631 — never exposed to guests
                              ▼
                        HP LaserJet 1020 (USB)

Venue LAN / management ──► operator UI :8090/operator
```

Keep the Print Host on the guest VLAN (or on a management interface with a
single guest ACL). Guests must not reach the venue LAN, the CUPS/IPP port, the
printer's admin interface, other guests, or `/operator`.

## Required rules

Apply these in the router/AP, not in the Print Host app:

1. **Guest isolation:** block guest-to-guest traffic (AP/client isolation).
2. **Allow exactly one service:** guest clients may reach
   `<print-host-ip>:8090/TCP` and nothing else on the internal network.
3. **Block internal networks:** deny guest traffic to all other LAN/RFC1918
   destinations, including `:631` and printer administration.
4. **DHCP/DNS:** allow guest clients to reach the router's DHCP/DNS services
   only.
5. **Internet:** optional. Enable a controlled WAN route only if an authorized
   payment provider is later introduced. Mock/local payment needs no WAN.
6. **Management:** allow `/operator` only from loopback and the management
   subnet. Set `server.trusted_lan_cidrs` accordingly; the app rejects operator
   page/API requests from other direct source IPs and does not trust
   `X-Forwarded-For`.

## Router examples

### UniFi / Omada / consumer mesh

- Create a Guest network/VLAN and enable client/guest isolation.
- Add a firewall rule allowing `Guest -> 10.42.0.10 TCP 8090`.
- Add a rule blocking `Guest -> RFC1918/LAN` below the allow rule.
- Add a rule blocking `Guest -> printer IP TCP 631`.
- Use the controller's guest voucher or temporary passphrase feature for
  expiring access. The Print Host shows the network name and one shared
  passphrase; per-customer vouchers stay in the controller.

### OpenWrt / Linux router

Use the template in `nftables/print-host-guest.nft` as a starting point. It
assumes:

- guest bridge/VLAN interface: `br-guest`
- venue LAN interface: `br-lan`
- WAN: `wan`
- Print Host: `10.42.0.10`
- app port: `8090`

Review the interface and address variables, then apply:

```bash
sudo nft -c -f nftables/print-host-guest.nft   # check syntax first
sudo nft -f nftables/print-host-guest.nft
```

The template allows only guest DHCP/DNS, guest-to-print-host TCP/8090, and
optional guest WAN; it drops guest-to-LAN, guest-to-guest, and guest-to-CUPS.
Make the rules persistent using your distribution's nftables service.

### macOS host acting as the guest gateway

If macOS Internet Sharing is the guest gateway, add the pf anchor template in
`pf/print-host-guest.conf`. Replace the interface, Print Host address, and LAN
subnet with the real values, load it into `/etc/pf.anchors/`, and reference the
anchor from `/etc/pf.conf`. Verify with:

```bash
sudo pfctl -nf /etc/pf.conf
sudo pfctl -f /etc/pf.conf
sudo pfctl -sr
```

macOS Internet Sharing is not a substitute for a managed guest VLAN. A travel
router with an explicit guest network is usually easier to secure.

## Temporary access

The app does not create or revoke Wi-Fi accounts. Use the router/controller for
time limits:

- guest vouchers with an expiry;
- temporary passphrase/PPSK with a schedule;
- a guest network schedule/expiry policy.

If using a shared passphrase, rotate it after the event and update
`PRINT_HOST_HOTSPOT_PASSWORD`; the QR on `/screen` changes after restart. A
per-customer PPSK/voucher integration with the controller is a future feature,
not part of this release.

## Guest-side verification

Run this from a laptop/phone on the guest network, not from the printer host:

```bash
APP_URL='http://10.42.0.10:8090' \
OPERATOR_URL='http://10.42.0.10:8090/operator/api/session' \
OTHER_LAN_URL='http://192.168.1.1' \
PRINTER_IP='10.42.0.10' \
./verify-guest-access.sh
```

Expected:

- `GET /healthz` on the app succeeds;
- `/operator/api/session` is blocked (403 or connection reset depending on the
  network ACL);
- another LAN address is unreachable;
- TCP port `631` on the printer/LAN is unreachable;
- guest-to-guest traffic is isolated.

A 403 from the app can happen even if the router ACL is missing because of
`trusted_lan_cidrs`; the script also checks direct network reachability so the
two layers are distinguishable.

## App configuration

```toml
[server]
bind_host = "0.0.0.0"       # or the specific interface address
public_base_url = "http://10.42.0.10:8090"
hotspot_ssid = "PrintHost-Guest"
hotspot_url = "http://10.42.0.10:8090"
trusted_lan_cidrs = ["127.0.0.1/32", "::1/128", "192.168.1.0/24"]
```

`PRINT_HOST_HOTSPOT_PASSWORD` stays in the service environment. Include the
guest subnet in **neither** `trusted_lan_cidrs` nor the operator allowlist.
